"""
Strategy Formatter - V2 策略执行结果格式化器

将 LiveExecutionResult 格式化为飞书推送卡片。
包含: 策略名/标的/账户信息, 市场快照, 资金概览+风控指标,
      股票/期权持仓表格(红绿标识), 信号管线汇总, 订单详情。
"""

from typing import Any

from src.business.notification.channels.feishu import FeishuCardBuilder


class StrategyFormatter:
    """V2 策略执行结果 → 飞书卡片"""

    def __init__(self, templates: dict[str, str] | None = None) -> None:
        self.templates = templates or {}

    def format_strategy_result(
        self,
        result: Any,
        strategy_name: str,
        symbols: list[str],
        account: str,
        dry_run: bool,
    ) -> dict[str, Any]:
        """格式化策略执行结果为飞书卡片"""
        # 确定卡片样式
        has_orders = len(result.orders) > 0
        has_signals = result.signals_generated > 0
        has_errors = len(result.errors) > 0

        if has_errors:
            color, emoji, status = "red", "❌", "ERROR"
        elif has_orders:
            color, emoji, status = "green", "✅", "EXECUTED"
        elif has_signals:
            color, emoji, status = "blue", "📋", ("DRY-RUN" if dry_run else "NO ORDER")
        else:
            color, emoji, status = "grey", "⏸️", "NO SIGNAL"

        title = f"{emoji} Strategy {strategy_name} [{status}]"
        elements: list[dict[str, Any]] = []

        # ── 摘要 ──
        elements.append(FeishuCardBuilder.create_fields([
            ("策略", strategy_name),
            ("标的", ", ".join(symbols)),
            ("账户", account.upper()),
            ("模式", "EXECUTE" if not dry_run else "DRY-RUN"),
        ]))
        elements.append(FeishuCardBuilder.create_divider())

        # ── 市场快照 ──
        if result.market_snapshot:
            ms = result.market_snapshot
            price_parts = [f"{sym}: **${p:,.2f}**" for sym, p in ms.prices.items()]
            vix_str = f"{ms.vix:.1f}" if ms.vix else "N/A"
            rfr_str = f"{ms.risk_free_rate:.2%}" if ms.risk_free_rate else "N/A"
            elements.append(FeishuCardBuilder.create_text_element(
                f"📊 **市场**: {' | '.join(price_parts)}\n"
                f"VIX: {vix_str} | 无风险利率: {rfr_str}"
            ))

        # ── 资金概览 + 风控指标 ──
        if result.portfolio_state:
            ps = result.portfolio_state
            elements.extend(self._format_capital_summary(ps))

            # ── 持仓表格 ──
            stocks = [p for p in ps.positions if p.is_stock]
            options = [p for p in ps.positions if p.is_option]

            if stocks:
                elements.append(self._format_stock_table(stocks))
            if options:
                elements.append(self._format_option_table(options))
            if not stocks and not options:
                elements.append(FeishuCardBuilder.create_text_element("暂无持仓"))

            elements.append(FeishuCardBuilder.create_divider())

        # ── 信号管线 ──
        elements.append(FeishuCardBuilder.create_text_element(
            f"🔄 **管线**: 信号 **{result.signals_generated}** → "
            f"风控后 **{result.signals_after_risk}** → "
            f"订单 **{result.orders_planned}** → "
            f"成交 **{len(result.orders)}**"
        ))

        # ── 策略决策上下文（全条件 & 订单/未下单缘由） ──
        strategy_ctx = getattr(result, "strategy_context", None) or {}
        if strategy_ctx:
            ctx_element = self._format_strategy_context(strategy_ctx)
            if ctx_element is not None:
                elements.append(ctx_element)

        # ── 订单详情 ──
        if result.orders:
            elements.append(FeishuCardBuilder.create_divider())
            from src.business.trading.models.order import OrderStatus

            for i, record in enumerate(result.orders[:10], 1):
                order = record.order
                is_success = order.status in (
                    OrderStatus.SUBMITTED, OrderStatus.FILLED,
                    OrderStatus.ACKNOWLEDGED, OrderStatus.APPROVED,
                )
                icon = "✅" if is_success else "❌"
                side = order.side.value.upper() if order.side else "N/A"
                price_str = f"${order.limit_price:.2f}" if order.limit_price else "MKT"
                symbol_str = order.underlying or order.symbol or "?"
                decision_tag = (
                    f" [{order.decision_type.upper()}]" if order.decision_type else ""
                )

                if order.is_option:
                    opt_type = (
                        order.option_type.capitalize() if order.option_type else "-"
                    )
                    strike_str = (
                        f"${order.strike:g}" if order.strike is not None else "-"
                    )
                    expiry_str = _format_expiry(order.expiry)
                    notional = 0.0
                    if order.limit_price is not None:
                        notional = (
                            order.limit_price
                            * order.quantity
                            * (order.contract_multiplier or 100)
                        )
                    contract_desc = (
                        f"{symbol_str} {opt_type} {strike_str} {expiry_str}"
                    )
                    line = (
                        f"{icon} #{i}{decision_tag} {side} {order.quantity} "
                        f"{contract_desc} @ {price_str}"
                    )
                    if notional:
                        line += f" (名义 ${notional:,.0f})"
                else:
                    line = (
                        f"{icon} #{i}{decision_tag} {side} {order.quantity} "
                        f"{symbol_str} @ {price_str}"
                    )

                if record.broker_order_id:
                    line += f" | IBKR#{record.broker_order_id}"
                line += f" | {record.broker_status or order.status.value}"

                elements.append(FeishuCardBuilder.create_text_element(line))

                if record.error_message:
                    elements.append(FeishuCardBuilder.create_text_element(
                        f"  ⚠️ {record.error_message}"
                    ))

        # ── 错误信息 ──
        if result.errors:
            elements.append(FeishuCardBuilder.create_divider())
            for err in result.errors[:5]:
                elements.append(FeishuCardBuilder.create_text_element(f"⚠️ {err}"))

        # ── Dry-run 提示 ──
        if dry_run and has_signals:
            elements.append(FeishuCardBuilder.create_divider())
            elements.append(FeishuCardBuilder.create_text_element(
                "⚠️ **DRY-RUN 模式**，信号不会执行。使用 `--execute` 实际下单。"
            ))

        # ── 时间戳 ──
        elements.append(FeishuCardBuilder.create_note(
            f"执行时间: {result.timestamp.strftime('%Y-%m-%d %H:%M:%S')}"
        ))

        return {
            "header": FeishuCardBuilder.create_header(title, color),
            "elements": elements,
        }

    # ── Private helpers ──

    def _format_strategy_context(self, ctx: dict[str, Any]) -> dict[str, Any] | None:
        """格式化策略决策上下文（L0动量 / SmartRisk / Tier4债市前瞻 / P0-P1执行护栏 / 决策缘由）。"""
        lines: list[str] = ["**🧠 策略决策上下文**"]

        summary = ctx.get("decision_summary")
        if summary:
            lines.append(f"• **缘由**: {summary}")

        # L0 动量 + 仓位映射
        score = ctx.get("momentum_score")
        target_pct = ctx.get("target_pct")
        if score is not None or target_pct is not None:
            parts: list[str] = []
            if score is not None:
                parts.append(f"动量 **{score}/7**")
            if ctx.get("raw_target") is not None:
                parts.append(f"原始目标 {float(ctx['raw_target']):.2f}x")
            if ctx.get("before_macro_target") is not None and target_pct is not None:
                before_m = float(ctx["before_macro_target"])
                after_m = float(target_pct)
                if abs(before_m - after_m) > 1e-6:
                    parts.append(f"Tier4压仓 {before_m:.2f}x→**{after_m:.2f}x**")
                else:
                    parts.append(f"目标 **{after_m:.2f}x**")
            elif target_pct is not None:
                parts.append(f"目标 **{float(target_pct):.2f}x**")
            if ctx.get("current_pct") is not None:
                parts.append(f"当前 {float(ctx['current_pct']):.2f}x")
            lines.append(f"• **L0 动量/仓位**: {' | '.join(parts)}")
            if ctx.get("score_detail"):
                lines.append(f"  `{ctx['score_detail']}`")

        # Tier 1~3 SmartRisk
        if any(k in ctx for k in ("vixterm_ratio", "panic_regime", "bear_regime")):
            sr_parts: list[str] = []
            if ctx.get("vixterm_ratio") is not None:
                v3m = ctx.get("vix3m")
                v3m_str = f" (VIX3M={float(v3m):.1f})" if v3m is not None else ""
                sr_parts.append(f"VIX/VIX3M={float(ctx['vixterm_ratio']):.3f}{v3m_str}")
            if ctx.get("panic_regime"):
                sr_parts.append(f"恐慌={ctx['panic_regime']}")
            if ctx.get("bear_regime"):
                sr_parts.append(f"熊市均线={ctx['bear_regime']}")
            if sr_parts:
                lines.append(f"• **SmartRisk**: {' | '.join(sr_parts)}")

        # Tier 4 宏观 / 债市前瞻调节器
        macro_regimes = ctx.get("macro_regimes") or {}
        macro_details = ctx.get("macro_details") or {}
        if macro_regimes:
            for mod_name, regime in macro_regimes.items():
                md = macro_details.get(mod_name) or {}
                if mod_name == "forward_bond":
                    bond_parts: list[str] = []
                    if md.get("dfii10") is not None:
                        sma_str = f", SMA50={md['dfii10_sma']:.2f}%" if md.get("dfii10_sma") is not None else ""
                        chg_str = f", 60dΔ={md['dfii10_chg']:+.2f}%" if md.get("dfii10_chg") is not None else ""
                        bond_parts.append(f"DFII10={md['dfii10']:.2f}%{sma_str}{chg_str}")
                    if md.get("dgs2") is not None:
                        bond_parts.append(f"DGS2={md['dgs2']:.2f}% (Δ={md.get('dgs2_chg', 0):+.2f}%)")
                    if md.get("t10yie") is not None:
                        bond_parts.append(f"T10YIE={md['t10yie']:.2f}% (Δ={md.get('t10yie_chg', 0):+.2f}%)")
                    if md.get("baa10y") is not None:
                        bond_parts.append(f"BAA10Y={md['baa10y']:.2f}% (Δ={md.get('baa10y_chg', 0):+.2f}%)")
                    info_str = f" ({'; '.join(bond_parts)})" if bond_parts else ""
                    lines.append(f"• **Tier 4 债市前瞻**: `{regime}`{info_str}")
                else:
                    lines.append(f"• **Tier 4 {mod_name}**: `{regime}`")

        # P0/P1 执行护栏
        eg = ctx.get("execution_guard") or {}
        if eg:
            mode = eg.get("mode", "")
            mode_label = {
                "fast_derisk": "P0 快速减仓(免冷却)",
                "slow_add": "P1 慢速加仓",
                "flat": "空仓观望",
                "full_exit": "全平清仓",
            }.get(mode, mode)
            eg_parts = [mode_label]
            if eg.get("delta_pct") is not None and mode in ("fast_derisk", "slow_add"):
                eg_parts.append(
                    f"偏离={float(eg['delta_pct']):+.2f}x (阈值±{float(eg.get('effective_threshold', 0)):.2f}x)"
                )
            if eg.get("effective_cooldown_days") is not None and mode in ("fast_derisk", "slow_add"):
                cd = eg["effective_cooldown_days"]
                bd = eg.get("busdays_since_rebalance")
                if eg.get("cooldown_bypassed"):
                    eg_parts.append("冷却已绕过")
                elif bd is not None:
                    eg_parts.append(f"冷却 {bd}/{cd} 交易日")
                else:
                    eg_parts.append(f"冷却要求 {cd} 交易日")
            lines.append(f"• **执行护栏**: {' | '.join(eg_parts)}")

        # 全天候稳健层 (SafeHavenSweep)
        sh = ctx.get("safe_haven_sweep") or {}
        if sh:
            sh_parts: list[str] = []
            bp = sh.get("budget_pct")
            if bp is not None:
                bear_tag = "(熊市扩容)" if sh.get("bear_expanded") else ""
                sh_parts.append(f"预算 {float(bp):.0%}{bear_tag}")
            weights = sh.get("weights") or {}
            held = sh.get("held") or {}
            if sh.get("funded_core_leaps"):
                sh_parts.append("减仓腾挪资金→QQQ LEAPS")
            elif weights:
                w_str = ", ".join(f"{k}:{float(v):.0%}" for k, v in weights.items())
                sh_parts.append(f"目标({w_str})")
            elif held:
                h_str = ", ".join(f"{k}×{v}" for k, v in held.items())
                sh_parts.append(f"持有({h_str})")
            elif sh.get("rebalance_due"):
                sh_parts.append("无达标资产→SHV")
            if sh.get("rebalance_due") is False and sh.get("rebalance_frequency"):
                bd = sh.get("busdays_since_rebalance")
                freq = sh["rebalance_frequency"]
                sh_parts.append(f"调仓冷却({bd}/{freq}日)" if bd is not None else f"非调仓日(每{freq}日)")
            lines.append(f"• **全天候稳健层**: {' | '.join(sh_parts)}")

            candidates = sh.get("candidates") or []
            if isinstance(candidates, list) and candidates:
                cand_parts: list[str] = []
                for c in candidates:
                    if not isinstance(c, dict):
                        continue
                    sym = str(c.get("symbol", "?"))
                    st = str(c.get("status", ""))
                    if st == "insufficient_data":
                        cand_parts.append(f"{sym}:数据不足({c.get('bars', 0)}/{c.get('need', '?')})")
                    elif "above_sma" in c:
                        px = c.get("close")
                        px_str = f"${float(px):.1f}" if px is not None else ""
                        cmp_op = ">" if c.get("above_sma") else "≤"
                        mom = c.get("mom_ret")
                        mom_str = f"{float(mom):+.1%}" if mom is not None else "N/A"
                        badge = "✓" if st == "selected" else ("✗" if st in ("below_sma", "neg_momentum") else "")
                        cand_parts.append(f"{sym} {px_str}{cmp_op}SMA({mom_str}{badge})")
                    elif "strength" in c:
                        badge = "✓" if st == "selected" else "✗"
                        cand_parts.append(f"{sym} 趋势{float(c['strength']):+.2f}({badge})")
                if cand_parts:
                    lines.append(f"  └ 候选评分: `{' | '.join(cand_parts)}`")

        if len(lines) <= 1:
            return None
        return FeishuCardBuilder.create_text_element("\n".join(lines))

    def _format_capital_summary(self, ps: Any) -> list[dict[str, Any]]:
        """资金概览 + 风控指标 (仿 dashboard _format_capital_section)"""
        elements: list[dict[str, Any]] = []

        # 总盈亏
        total_pnl = sum(p.unrealized_pnl for p in ps.positions if p.unrealized_pnl)
        pnl_str = f"${total_pnl:+,.0f}" if total_pnl else "$0"

        elements.append(FeishuCardBuilder.create_text_element(
            f"**💰 资金概览**\n"
            f"总权益: **${ps.nlv:,.0f}** | "
            f"现金: ${ps.cash:,.0f} | "
            f"未实现盈亏: {pnl_str}"
        ))

        # 风控指标
        margin_util = ps.margin_used / ps.nlv if ps.nlv > 0 else 0
        cash_ratio = ps.cash / ps.nlv if ps.nlv > 0 else 0

        margin_icon = _pillar_status(margin_util, 0.4, 0.7, higher_is_better=False)
        cash_icon = _pillar_status(cash_ratio, 0.3, 0.1, higher_is_better=True)

        elements.append(FeishuCardBuilder.create_text_element(
            f"**🛡️ 风控指标**\n"
            f"{margin_icon} 保证金使用率: {margin_util:.1%} (目标<40%)\n"
            f"{cash_icon} 现金比率: {cash_ratio:.1%} (目标>30%)\n"
            f"持仓: {len(ps.positions)} 个"
        ))

        return elements

    def _format_stock_table(self, positions: list[Any]) -> dict[str, Any]:
        """股票持仓 Markdown 表格 (仿 dashboard _format_stock_market_table)"""
        content = "**📈 股票持仓**\n\n"
        content += "| 标的 | 数量 | 现价 | 成本 | 市值 | 盈亏% | 盈亏$ | 状态 |\n"
        content += "|:----:|-----:|-----:|-----:|------:|------:|------:|:----:|\n"

        for p in positions:
            symbol = p.instrument.symbol[:10]
            qty = f"{p.quantity}"
            price = f"{p.current_price:.2f}"
            cost = f"{p.entry_price:.2f}"
            mkt_val = f"${p.market_value:,.0f}"

            # PnL %
            entry_cost = p.entry_price * abs(p.quantity) * p.lot_size
            pnl_pct = p.unrealized_pnl / entry_cost if entry_cost > 0 else 0
            pnl_pct_str = f"{pnl_pct:+.1%}"
            pnl_val = f"${p.unrealized_pnl:+,.0f}" if p.unrealized_pnl else "$0"

            # 状态
            if pnl_pct > 0.05:
                status = "🟢"
            elif pnl_pct < -0.05:
                status = "🔴"
            else:
                status = ""

            content += f"| {symbol} | {qty} | {price} | {cost} | {mkt_val} | {pnl_pct_str} | {pnl_val} | {status} |\n"

        return FeishuCardBuilder.create_text_element(content)

    def _format_option_table(self, positions: list[Any]) -> dict[str, Any]:
        """期权持仓 Markdown 表格"""
        content = "**📊 期权持仓**\n\n"
        content += "| 标的 | 类型 | 行权价 | Expiry | DTE | Qty | 成本 | 现价 | PnL$ | 状态 |\n"
        content += "|:----:|:----:|------:|:------:|----:|----:|-----:|-----:|-----:|:----:|\n"

        for p in positions:
            underlying = p.instrument.underlying
            opt_type = p.instrument.right.value.capitalize() if p.instrument.right else "-"
            strike = f"{p.instrument.strike:.0f}" if p.instrument.strike else "-"
            expiry = p.instrument.expiry.strftime("%y%m%d") if p.instrument.expiry else "-"
            dte = str(p.dte) if p.dte is not None else "-"
            qty = f"{p.quantity}"
            cost = f"{abs(p.entry_price):.2f}"
            price = f"{abs(p.current_price):.2f}"
            pnl_val = f"${p.unrealized_pnl:+,.0f}" if p.unrealized_pnl else "$0"

            # PnL %
            entry_cost = abs(p.entry_price) * abs(p.quantity) * p.lot_size
            pnl_pct = p.unrealized_pnl / entry_cost if entry_cost > 0 else 0

            # 状态
            status = "🟢"
            if p.dte is not None and p.dte <= 7:
                status = "🔴"
            elif pnl_pct < -0.5:
                status = "🔴"

            content += f"| {underlying} | {opt_type} | {strike} | {expiry} | {dte} | {qty} | {cost} | {price} | {pnl_val} | {status} |\n"

        return FeishuCardBuilder.create_text_element(content)


def _format_expiry(expiry: str | None) -> str:
    """Normalize expiry (YYYYMMDD 或 YYYY-MM-DD) 为 YYYY-MM-DD。"""
    if not expiry:
        return "-"
    s = expiry.strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"
    return s


def _pillar_status(
    val: float,
    green_threshold: float,
    yellow_threshold: float,
    higher_is_better: bool = False,
) -> str:
    """风控指标颜色 (复用 dashboard 逻辑)"""
    if higher_is_better:
        if val >= green_threshold:
            return "🟢"
        elif val >= yellow_threshold:
            return "🟡"
        else:
            return "🔴"
    else:
        if val <= green_threshold:
            return "🟢"
        elif val <= yellow_threshold:
            return "🟡"
        else:
            return "🔴"
