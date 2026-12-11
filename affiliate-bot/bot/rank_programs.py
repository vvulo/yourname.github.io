"""アフィリエイト案件を「1クリックあたり期待収益(EPC)」で順位付けする。

EPC = 報酬額 × 成約率 × 承認率
X で使えない案件（sns_x_allowed != yes）は投稿対象から除外する。
結果は out/program_ranking.md に出力。
"""
from __future__ import annotations

from . import core


def epc(p: dict) -> float:
    try:
        return float(p["payout_yen"]) * float(p["est_cvr"]) * float(p["approval_rate"])
    except (KeyError, ValueError):
        return 0.0


def ranked(programs: list[dict] | None = None) -> list[dict]:
    programs = core.read_csv("programs.csv") if programs is None else programs
    rows = [dict(p, epc=epc(p)) for p in programs]
    return sorted(rows, key=lambda r: r["epc"], reverse=True)


def usable_epc_map() -> dict[str, float]:
    return {p["id"]: p["epc"] for p in ranked() if p.get("sns_x_allowed", "").strip().lower() == "yes"}


def main() -> None:
    rows = ranked()
    lines = [
        "# 案件ランキング（1クリックあたり期待収益）",
        "",
        "数値は data/programs.csv の目安。ASP管理画面の実数で更新すると精度が上がります。",
        "",
        "| 順位 | 案件 | ASP | 報酬 | 成約率 | 承認率 | EPC(円) | X投稿 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(rows, 1):
        flag = {"yes": "○ 使用中", "check": "要確認", "no": "× 不可"}.get(r["sns_x_allowed"], r["sns_x_allowed"])
        lines.append(
            f"| {i} | {r['name']} | {r['asp']} | {r['payout_yen']}円 | {float(r['est_cvr']):.1%} "
            f"| {float(r['approval_rate']):.0%} | {r['epc']:.1f} | {flag} |"
        )
    lines += ["", "※「要確認」は ASP の案件詳細で SNS(X) 掲載可なら programs.csv を yes に変更してください。"]
    core.OUT.mkdir(exist_ok=True)
    (core.OUT / "program_ranking.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
