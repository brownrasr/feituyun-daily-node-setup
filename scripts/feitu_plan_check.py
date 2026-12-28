#!/usr/bin/env python3
"""飞兔云（Feituyun）套餐流量折算与模板完整性检查脚本。

纯 Python 3 标准库实现，支持离线计算：
1. 按月付、半年/年付特惠与一次性不限时三类档位，折算月均花费与每 GB 成本；
2. 按个人输入的月需流量与使用周期（月）筛选满足条件的档位并给出预算排序；
3. 顺带校验 configs/clash_feitu_template.yaml 是否包含必需的分组与分流规则。
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Dict, List, Optional


@dataclass(frozen=True)
class FeituPlan:
    code: str
    name: str
    category: str  # "monthly" | "promo" | "onetime"
    price_cny: float
    period_months: Optional[int]  # None 表示一次性用完为止
    quota_gb: float
    multiplier: float = 1.0
    note: str = ""

    @property
    def total_quota_gb(self) -> float:
        if self.period_months is None:
            return self.quota_gb
        return self.quota_gb * self.period_months

    @property
    def monthly_equivalent_cny(self) -> Optional[float]:
        if self.period_months is None:
            return None
        return self.price_cny / self.period_months

    @property
    def cny_per_gb(self) -> float:
        return self.price_cny / self.total_quota_gb

    def covers_need(self, monthly_need_gb: float, horizon_months: int) -> bool:
        if self.period_months is None:
            return self.quota_gb >= monthly_need_gb * horizon_months
        return self.quota_gb >= monthly_need_gb

    def horizon_cost(self, horizon_months: int) -> float:
        if self.period_months is None:
            return self.price_cny
        cycles = (horizon_months + self.period_months - 1) // self.period_months
        return self.price_cny * cycles


PLANS: List[FeituPlan] = [
    FeituPlan("m118", "月付 118G", "monthly", 9.9, 1, 118.0, note="起步试水档，1 倍率中转"),
    FeituPlan("m218", "月付 218G", "monthly", 16.9, 1, 218.0, note="日常多端主力，1 倍率中转"),
    FeituPlan("m450", "月付 450G", "monthly", 29.9, 1, 450.0, note="高清流媒体与多端并发"),
    FeituPlan("m1000", "月付 1000G", "monthly", 49.9, 1, 1000.0, note="重度下载/大流量月付"),
    FeituPlan("m2000", "月付 2000G", "monthly", 99.9, 1, 2000.0, note="大流量工作室或多人共享"),
    FeituPlan("m10000", "月付 10000G", "monthly", 474.0, 1, 10000.0, note="超高流量月付档"),
    FeituPlan("p168h", "半年特惠 168G", "promo", 55.0, 6, 168.0, note="每月 168G，折合 ¥9.17/月"),
    FeituPlan("p98y", "年付特惠 98G", "promo", 98.0, 12, 98.0, note="每月 98G，折合 ¥8.17/月"),
    FeituPlan("p198y", "年付特惠 198G", "promo", 138.0, 12, 198.0, note="每月 198G，折合 ¥11.50/月"),
    FeituPlan("p298y", "年付特惠 298G", "promo", 198.0, 12, 298.0, note="每月 298G，折合 ¥16.50/月"),
    FeituPlan("o100", "一次性 100G", "onetime", 29.9, None, 100.0, note="不按月清零，用完为止"),
    FeituPlan("o200", "一次性 200G", "onetime", 59.9, None, 200.0, note="不按月清零，用完为止"),
    FeituPlan("o500", "一次性 500G", "onetime", 99.9, None, 500.0, note="不按月清零，用完为止"),
]


def check_template(template_path: Path) -> Dict[str, object]:
    if not template_path.exists():
        return {"exists": False, "passed": False, "issues": [f"模板不存在：{template_path}"]}

    raw = template_path.read_text(encoding="utf-8")
    required_groups = [
        "DAILY-PROXY",
        "AUTO-NEARBY",
        "STREAMING-MEDIA",
        "AI-SERVICES",
        "HK-POOL",
        "TW-POOL",
        "JP-POOL",
        "SG-POOL",
        "US-POOL",
    ]
    required_rules = ["openai.com", "netflix.com", "GEOIP,CN,DIRECT", "MATCH,DAILY-PROXY"]

    missing_groups = [
        g for g in required_groups if not re.search(rf'name:\s*"{re.escape(g)}"', raw)
    ]
    missing_rules = [r for r in required_rules if r not in raw]
    issues: List[str] = []
    if missing_groups:
        issues.append("缺少分组：" + ", ".join(missing_groups))
    if missing_rules:
        issues.append("缺少规则：" + ", ".join(missing_rules))

    return {
        "exists": True,
        "path": str(template_path),
        "passed": len(issues) == 0,
        "issues": issues,
        "has_placeholder_url": "example.invalid/paste-feitu-subscription-here" in raw,
    }


def evaluate_plans(
    monthly_need_gb: float,
    horizon_months: int,
    category: str,
) -> List[Dict[str, object]]:
    rows: List[Dict[str, object]] = []
    for p in PLANS:
        if category != "all" and p.category != category:
            continue
        covered = p.covers_need(monthly_need_gb, horizon_months)
        total_cost = round(p.horizon_cost(horizon_months), 2)
        monthly_eq = round(p.monthly_equivalent_cny, 2) if p.monthly_equivalent_cny is not None else None
        rows.append(
            {
                "code": p.code,
                "name": p.name,
                "category": p.category,
                "price_cny": p.price_cny,
                "quota_gb": p.quota_gb,
                "period_months": p.period_months,
                "monthly_equivalent_cny": monthly_eq,
                "cny_per_gb": round(p.cny_per_gb, 4),
                "horizon_cost_cny": total_cost,
                "covered": covered,
                "note": p.note,
            }
        )
    return rows


def render_report(
    rows: List[Dict[str, object]],
    monthly_need_gb: float,
    horizon_months: int,
    template_audit: Dict[str, object],
) -> str:
    lines: List[str] = []
    lines.append(
        f"飞兔云套餐折算检查 | 设定月需：{monthly_need_gb:.0f} GB/月 | 核算周期：{horizon_months} 个月"
    )
    lines.append("-" * 90)
    lines.append(
        f"{'套餐':<14} {'标价':>9} {'折合月费':>10} {'配额':>12} {'元/GB':>8} {f'{horizon_months}月预算':>10}  {'适配'}"
    )
    lines.append("-" * 90)

    matched: List[Dict[str, object]] = []
    for r in rows:
        price_str = f"¥{r['price_cny']:.1f}"
        meq = r["monthly_equivalent_cny"]
        meq_str = f"¥{meq:.2f}/月" if meq is not None else "一次性"
        q_str = f"{r['quota_gb']:.0f}G/月" if r["period_months"] is not None else f"{r['quota_gb']:.0f}G总量"
        fit = "满足" if r["covered"] else "不足"
        if r["covered"]:
            matched.append(r)
        lines.append(
            f"{str(r['name']):<14} {price_str:>9} {meq_str:>10} {q_str:>12} {r['cny_per_gb']:>8.4f} ¥{r['horizon_cost_cny']:>9.2f}  {fit}"
        )

    lines.append("-" * 90)
    if matched:
        best = min(matched, key=lambda x: float(x["horizon_cost_cny"]))
        lines.append(
            f"周期预算最低匹配：{best['name']}（{horizon_months} 个月预计 ¥{best['horizon_cost_cny']:.2f}，约 ¥{best['cny_per_gb']:.4f}/GB）"
        )
    else:
        lines.append("当前筛选范围内无单档完全覆盖，请放宽 --category 或提高档位。")

    lines.append("")
    status = "PASS" if template_audit.get("passed") else "FAIL"
    lines.append(f"模板静态检查（{template_audit.get('path')}）：{status}")
    if template_audit.get("has_placeholder_url"):
        lines.append("提示：模板中的订阅地址为占位符，导入客户端前请替换为个人有效订阅链接。")
    for issue in template_audit.get("issues", []):  # type: ignore[union-attr]
        lines.append(f"[ERROR] {issue}")

    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    default_tpl = Path(__file__).resolve().parent.parent / "configs" / "clash_feitu_template.yaml"
    parser = argparse.ArgumentParser(description="飞兔云套餐流量/单价折算与 Clash 模板检查工具")
    parser.add_argument("--need-gb", type=float, default=150.0, help="预估每月流量需求 GB（默认 150）")
    parser.add_argument("--months", type=int, default=6, help="预算核算周期（月，默认 6）")
    parser.add_argument(
        "--category",
        choices=("all", "monthly", "promo", "onetime"),
        default="all",
        help="筛选档位类型：all / monthly / promo / onetime（默认 all）",
    )
    parser.add_argument("--template", type=Path, default=default_tpl, help="Clash 分组模板路径")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    rows = evaluate_plans(args.need_gb, args.months, args.category)
    tpl_audit = check_template(args.template)

    if args.json:
        print(
            json.dumps(
                {
                    "need_gb_per_month": args.need_gb,
                    "horizon_months": args.months,
                    "category": args.category,
                    "plans": rows,
                    "template_audit": tpl_audit,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(render_report(rows, args.need_gb, args.months, tpl_audit))

    return 0 if tpl_audit.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
