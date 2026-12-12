"""직사각형 서버 박스 + 내부 100/200/300/400 배치 + 200↔100 구간 Diff 인스펙터 독립형 HTML 렌더러.

핵심 반영 사항:
- 직선 Lifeline 제거 → 각 서버/인터페이스(CHANNEL, MCI, CORE_A, EAI, CORE_B)를 세로 직사각형 박스로 표시
- 인터페이스 2종 구분 배지:
  * MCI: 채널(단말·무인공과금기·인터넷뱅킹·스마트뱅킹) ↔ 내부서버
  * EAI: 내부서버 ↔ 내부서버 / 내부 ↔ 대외기관
- 100/400(본요청·응답 1세트) vs 200/300(다중 외부 송수신 #1, #2, ...)를 직사각형 박스 내부에 시각적으로 배치
- 같은 hop_id의 송신(200) → 수신(100) 및 응답(400) → 수신(300)을 수평 화살표로 연결하고,
  클릭 한 번으로 우측 인스펙터에서 '200 ↔ 100 구간 비교(Diff)'와 개별 JSON/700B 헤더/원문을 즉시 확인!
"""

import html as html_lib
import json

from src.schemas import UnifiedLog

SYSTEM_ORDER = ["CHANNEL", "MCI", "CORE_A", "EAI", "CORE_B"]
SYSTEM_META = {
    "CHANNEL": ("채널 (스마트뱅킹)", "JSON · 200/300", "role-channel"),
    "MCI": ("채널↔내부 I/F", "XML · MCI", "role-mci"),
    "CORE_A": ("내부 업무서버 A", "FLAT · 100/400 + 다중 200/300", "role-internal"),
    "EAI": ("내부↔내부·대외 I/F", "XML · EAI", "role-eai"),
    "CORE_B": ("계정계 원장서버 B", "FLAT · 100/400", "role-internal"),
}


def build_rectangular_flow_svg(logs: list[UnifiedLog], hop_pairs: list[dict]) -> str:
    """5개 서버 직사각형 박스 내부에 100/200/300/400 블록을 배치하고, 홉 화살표(200→100, 400→300)로 연결한 SVG를 생성합니다."""
    col_w = 166
    col_gap = 38
    margin_x = 20
    top_y = 16
    header_h = 56
    row_h = 56
    box_start_y = top_y + header_h + 14

    num_rows = max(len(hop_pairs), 1)
    rect_h = header_h + 14 + num_rows * row_h + 18
    svg_w = margin_x * 2 + len(SYSTEM_ORDER) * col_w + (len(SYSTEM_ORDER) - 1) * col_gap
    svg_h = top_y + rect_h + 20

    col_x = {name: margin_x + i * (col_w + col_gap) for i, name in enumerate(SYSTEM_ORDER)}
    first_err_idx = next((i for i, l in enumerate(logs) if l["error_code"]), -1)

    parts = [
        f'<svg id="guid-rect-svg" viewBox="0 0 {svg_w} {svg_h}" width="100%" xmlns="http://www.w3.org/2000/svg">',
        "<defs>",
        '<marker id="arr-req" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#3b82f6"/></marker>',
        '<marker id="arr-res" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#10b981"/></marker>',
        '<marker id="arr-err" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#ef4444"/></marker>',
        '<marker id="arr-diff" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#f59e0b"/></marker>',
        "</defs>",
    ]

    # 1. 각 서버/인터페이스 세로 직사각형 박스 컨테이너 (직선 Lifeline 대신 직사각형!)
    for name in SYSTEM_ORDER:
        x = col_x[name]
        subtitle, fmt_tag, role_cls = SYSTEM_META[name]
        parts.append(f'<g class="srv-container {role_cls}">')
        parts.append(f'<rect class="srv-rect" x="{x}" y="{top_y}" width="{col_w}" height="{rect_h}" rx="12"/>')
        parts.append(f'<rect class="srv-head" x="{x}" y="{top_y}" width="{col_w}" height="{header_h}" rx="12"/>')
        parts.append(f'<rect class="srv-head-sq" x="{x}" y="{top_y + header_h - 12}" width="{col_w}" height="12"/>')
        parts.append(f'<text class="srv-title" x="{x + col_w/2}" y="{top_y + 22}" text-anchor="middle">{name}</text>')
        parts.append(f'<text class="srv-sub" x="{x + col_w/2}" y="{top_y + 38}" text-anchor="middle">{html_lib.escape(subtitle)}</text>')
        parts.append(f'<text class="srv-tag" x="{x + col_w/2}" y="{top_y + 51}" text-anchor="middle">{html_lib.escape(fmt_tag)}</text>')
        parts.append("</g>")

    # 2. 매 홉(Hop)마다 송신 박스(200 또는 400) ↔ 수신 박스(100 또는 300) 배치 + 화살표 연결
    node_pad = 12
    node_w = col_w - node_pad * 2
    node_h = 40

    for row_idx, hop in enumerate(hop_pairs):
        y = box_start_y + row_idx * row_h
        cy = y + node_h / 2
        s_idx = hop["sender_idx"]
        r_idx = hop["receiver_idx"]
        s_log = logs[s_idx]
        r_log = logs[r_idx]
        is_req = hop["kind"] == "REQ_200_TO_100"
        is_err = bool(s_log["error_code"] or r_log["error_code"])
        has_diff = hop["has_diff"]

        # 송신·수신 노드 2개 그리기 (각 서버 직사각형 내부!)
        for idx, lg in ((s_idx, s_log), (r_idx, r_log)):
            bx = col_x[lg["source_system"]] + node_pad
            step = lg["step_code"]
            is_root = idx == first_err_idx
            is_node_err = bool(lg["error_code"])
            step_cls = f"step-{step}"
            extra = " is-root" if is_root else (" is-err" if is_node_err else "")
            call_tag = f" #{lg['call_seq']}" if lg["call_seq"] > 0 else ""
            kind_txt = {100: "본요청", 200: "송신요청", 300: "송신응답", 400: "본응답"}[step]
            top_txt = f"{step} {kind_txt}{call_tag}" + (" ★ROOT" if is_root else "")
            sub_txt = f"{lg['tx_code']} · {lg['elapsed_ms']}ms" + (f" · {lg['error_code']}" if is_node_err else "")

            parts.append(f'<g class="log-node {step_cls}{extra}" data-idx="{idx}" onclick="window.__selectLog({idx})">')
            parts.append(f'<rect class="node-box" x="{bx}" y="{y}" width="{node_w}" height="{node_h}" rx="8"/>')
            parts.append(f'<text class="node-main" x="{bx + node_w/2}" y="{y + 17}" text-anchor="middle">{html_lib.escape(top_txt)}</text>')
            parts.append(f'<text class="node-sub" x="{bx + node_w/2}" y="{y + 32}" text-anchor="middle">{html_lib.escape(sub_txt)}</text>')
            parts.append("</g>")

        # 두 서버 직사각형 사이의 수평 화살표 (200 → 100 또는 400 → 300)
        sx_left = col_x[s_log["source_system"]] + node_pad
        rx_left = col_x[r_log["source_system"]] + node_pad
        if sx_left < rx_left:
            ax1, ax2 = sx_left + node_w, rx_left
        else:
            ax1, ax2 = sx_left, rx_left + node_w
        mid_x = (ax1 + ax2) / 2

        if is_err:
            stroke, marker = "#ef4444", "url(#arr-err)"
        elif has_diff and is_req:
            stroke, marker = "#f59e0b", "url(#arr-diff)"
        elif is_req:
            stroke, marker = "#3b82f6", "url(#arr-req)"
        else:
            stroke, marker = "#10b981", "url(#arr-res)"

        dash = "" if is_req else ' stroke-dasharray="5 3"'
        pair_label = "200→100" if is_req else "400→300"
        if has_diff and is_req:
            pair_label = "DIFF!"

        parts.append(f'<g class="hop-link {"has-diff" if has_diff else ""} {"is-err" if is_err else ""}" data-hop="{row_idx}" onclick="window.__selectHop({row_idx})">')
        parts.append(f'<line x1="{ax1}" y1="{cy}" x2="{ax2}" y2="{cy}" stroke="{stroke}" stroke-width="2.4"{dash} marker-end="{marker}"/>')
        pill_w = 50
        parts.append(f'<rect class="hop-pill" x="{mid_x - pill_w/2}" y="{cy - 18}" width="{pill_w}" height="15" rx="7" fill="{stroke}"/>')
        parts.append(f'<text class="hop-text" x="{mid_x}" y="{cy - 7.5}" text-anchor="middle">{pair_label}</text>')
        parts.append("</g>")

    parts.append("</svg>")
    return "".join(parts)


def build_hop_table_html(hop_pairs: list[dict]) -> str:
    """200↔100 / 400↔300 홉 비교 빠른 선택 카드 목록을 생성합니다."""
    items = []
    for i, hop in enumerate(hop_pairs):
        is_req = hop["kind"] == "REQ_200_TO_100"
        badge_cls = "chip err" if hop["has_error"] else ("chip diff" if hop["has_diff"] and is_req else ("chip req" if is_req else "chip res"))
        diff_cnt = hop["diff_count"]
        diff_txt = f" · 차이 {diff_cnt}건" if diff_cnt > 0 else " · 일치"
        items.append(
            f'<button type="button" class="{badge_cls}" onclick="window.__selectHop({i})">'
            f'#{i+1} {hop["label"]}{diff_txt}</button>'
        )
    return "".join(items)


def build_standalone_report_html(
    *,
    guid: str,
    tx_key: str,
    guid_date: str,
    normalized_logs: list[UnifiedLog],
    hop_pairs: list[dict],
    flow_diagram_svg: str,
    hop_summary_html: str,
    error_analysis: dict,
) -> str:
    first_err_idx = error_analysis.get("first_error_idx", -1)
    default_idx = first_err_idx if first_err_idx >= 0 else 0
    total_ms = max((l["elapsed_ms"] or 0 for l in normalized_logs), default=0)
    has_error = bool(error_analysis.get("found"))
    tx_code = normalized_logs[0]["tx_code"] if normalized_logs else "-"
    req_diff_hops = [i for i, h in enumerate(hop_pairs) if h["kind"] == "REQ_200_TO_100" and h["has_diff"]]

    log_payloads = []
    for i, l in enumerate(normalized_logs):
        if i == first_err_idx:
            role = "최초 에러 발생 (ROOT CAUSE)"
        elif l["error_code"]:
            role = "에러 전파 구간"
        else:
            role = "정상 구간"
        # 이 로그가 속한 hop 인덱스 찾기
        linked_hop_idx = next(
            (hi for hi, h in enumerate(hop_pairs) if h["sender_idx"] == i or h["receiver_idx"] == i),
            -1,
        )
        log_payloads.append({
            "idx": i,
            "role": role,
            "isError": bool(l["error_code"]),
            "isRoot": i == first_err_idx,
            "linkedHopIdx": linked_hop_idx,
            "body_format": l["body_format"],
            "header_700B": {
                "guid": l["guid"],
                "tx_key": l["tx_key"],
                "seq_no": l["seq_no"],
                "call_seq": l["call_seq"],
                "hop_id": l["hop_id"],
                "step_code": l["step_code"],
                "step_label": l["step_label"],
                "source_system": l["source_system"],
                "system_role": l["system_role"],
                "from_system": l["from_system"],
                "to_system": l["to_system"],
                "direction": l["direction"],
                "msg_type": l["msg_type"],
                "tx_code": l["tx_code"],
                "timestamp": l["timestamp"],
                "elapsed_ms": l["elapsed_ms"],
                "error_code": l["error_code"],
                "error_message": l["error_message"],
            },
            "parsed_body_json": l["parsed_body"],
            "raw_body": l["raw_body"],
            "wiki_hits": error_analysis.get("wiki_hits", []) if l["error_code"] else [],
        })

    logs_json = json.dumps(log_payloads, ensure_ascii=False).replace("</", "<\\/")
    hops_json = json.dumps(hop_pairs, ensure_ascii=False).replace("</", "<\\/")

    if has_error:
        wiki_html = ""
        for hit in error_analysis.get("wiki_hits", []):
            wiki_html += (
                f'<div class="wiki-item"><b>[{html_lib.escape(hit["id"])}] {html_lib.escape(hit["title"])}</b>'
                f'<p>{html_lib.escape(hit["summary"])}</p>'
                f'<div class="wiki-res">조치 가이드: {html_lib.escape(hit["resolution"])}</div></div>'
            )
        diff_btn = (
            f'<button type="button" class="diff-jump-btn" onclick="window.__selectHop({req_diff_hops[0]})">200↔100 차이 구간 바로 비교</button>'
            if req_diff_hops else ""
        )
        status_banner = f"""
        <section class="banner err-banner">
          <div class="banner-head">
            <span class="pill err">★ ROOT CAUSE 감지</span>
            <span class="banner-title">경로 {error_analysis['first_error_seq']:03d} · {error_analysis['error_server']} [{error_analysis['first_error_step']}] — {error_analysis['error_code']}</span>
            <div style="margin-left:auto;display:flex;gap:8px;">
              {diff_btn}
              <button type="button" class="jump-btn" onclick="window.__selectLog({first_err_idx})">최초 에러 노드 보기</button>
            </div>
          </div>
          <div class="banner-msg">{html_lib.escape(str(error_analysis['error_message']))}</div>
          <div class="banner-prop"><b>에러 전파 경로:</b> {html_lib.escape(str(error_analysis['propagation_path']))}</div>
          {wiki_html}
        </section>
        """
    else:
        status_banner = """
        <section class="banner ok-banner">
          <div class="banner-head">
            <span class="pill ok">✓ 정상 거래</span>
            <span class="banner-title">CHANNEL → MCI → CORE_A → EAI → CORE_B 전 구간(다중 200/300 포함) 정상 완료되었습니다.</span>
          </div>
        </section>
        """

    return f"""<!DOCTYPE html>
<html lang="ko" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>GUID 거래 로그 분석 리포트 — {html_lib.escape(guid)}</title>
<style>
  :root {{
    --bg: #0b1120; --surface: #111827; --surface2: #1e293b; --border: #263248;
    --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8;
    --svg-bg: #0c1425; --srv-bg: #111c33; --srv-border: #2c3e5e; --node-bg: #17243d; --code-bg: #090e1a;
  }}
  html[data-theme="light"] {{
    --bg: #f1f5f9; --surface: #ffffff; --surface2: #f8fafc; --border: #cbd5e1;
    --text: #0f172a; --muted: #475569; --accent: #0284c7;
    --svg-bg: #f8fafc; --srv-bg: #ffffff; --srv-border: #cbd5e1; --node-bg: #f1f5f9; --code-bg: #0f172a;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans KR", sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; }}
  .wrap {{ max-width: 1520px; margin: 0 auto; padding: 18px 22px 36px; }}
  .topbar {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 14px; }}
  .title-box h1 {{ margin: 0; font-size: 20px; font-weight: 800; }}
  .title-box .sub {{ font-size: 12px; color: var(--muted); font-family: ui-monospace, Menlo, monospace; margin-top: 2px; }}
  .controls {{ display: flex; gap: 8px; }}
  .btn {{ border: 1px solid var(--border); background: var(--surface); color: var(--text); padding: 7px 12px; border-radius: 8px; font-size: 12px; font-weight: 600; cursor: pointer; }}
  .btn:hover {{ border-color: var(--accent); }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 10px; margin-bottom: 14px; }}
  .kpi {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 10px 13px; }}
  .kpi .k {{ font-size: 11px; color: var(--muted); }}
  .kpi .v {{ font-size: 15px; font-weight: 800; margin-top: 2px; }}
  .kpi .v.err {{ color: #f87171; }} .kpi .v.ok {{ color: #34d399; }}
  .banner {{ border-radius: 12px; padding: 14px 16px; margin-bottom: 16px; border: 1px solid; }}
  .err-banner {{ background: rgba(239, 68, 68, 0.10); border-color: rgba(239, 68, 68, 0.45); }}
  .ok-banner {{ background: rgba(16, 185, 129, 0.10); border-color: rgba(16, 185, 129, 0.45); }}
  .banner-head {{ display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 6px; }}
  .pill {{ font-size: 11px; font-weight: 800; padding: 3px 9px; border-radius: 999px; color: #fff; }}
  .pill.err {{ background: #dc2626; }} .pill.ok {{ background: #059669; }} .pill.diff {{ background: #d97706; }}
  .banner-title {{ font-weight: 700; font-size: 14px; }}
  .banner-msg {{ font-size: 13px; margin-bottom: 4px; }}
  .banner-prop {{ font-size: 12px; color: var(--muted); }}
  .jump-btn {{ background: #dc2626; color: #fff; border: none; border-radius: 7px; padding: 5px 10px; font-size: 12px; font-weight: 700; cursor: pointer; }}
  .diff-jump-btn {{ background: #d97706; color: #fff; border: none; border-radius: 7px; padding: 5px 10px; font-size: 12px; font-weight: 700; cursor: pointer; }}
  .wiki-item {{ margin-top: 10px; padding: 10px 12px; border-radius: 8px; background: var(--surface); border: 1px solid var(--border); font-size: 12.5px; }}
  .wiki-item p {{ margin: 4px 0; color: var(--muted); }}
  .wiki-res {{ color: var(--accent); font-weight: 600; }}
  .main-grid {{ display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(360px, 1fr); gap: 16px; align-items: start; }}
  @media (max-width: 1100px) {{ .main-grid {{ grid-template-columns: 1fr; }} }}
  .panel {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 14px; }}
  .panel-title {{ font-size: 13.5px; font-weight: 800; margin: 0 0 10px 0; display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }}
  .panel-hint {{ font-size: 11.5px; font-weight: 500; color: var(--muted); }}
  .legend-bar {{ display: flex; flex-wrap: wrap; gap: 12px; font-size: 11.5px; color: var(--muted); margin-bottom: 10px; }}
  .legend-dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 4px; vertical-align: middle; }}

  /* 직사각형 서버 박스 & 내부 100/200/300/400 노드 스타일 */
  #guid-rect-svg {{ background: var(--svg-bg); border: 1px solid var(--border); border-radius: 10px; display: block; }}
  .srv-rect {{ fill: var(--srv-bg); stroke: var(--srv-border); stroke-width: 1.5; }}
  .srv-title {{ fill: #ffffff; font-size: 13.5px; font-weight: 800; }}
  .srv-sub {{ fill: #e2e8f0; font-size: 10px; font-weight: 600; }}
  .srv-tag {{ fill: #cbd5e1; font-size: 9.5px; font-family: ui-monospace, monospace; }}
  .role-channel .srv-head, .role-channel .srv-head-sq {{ fill: #334155; }}
  .role-mci .srv-head, .role-mci .srv-head-sq {{ fill: #0e7490; }}
  .role-internal .srv-head, .role-internal .srv-head-sq {{ fill: #3730a3; }}
  .role-eai .srv-head, .role-eai .srv-head-sq {{ fill: #b45309; }}

  .log-node {{ cursor: pointer; }}
  .log-node .node-box {{ fill: var(--node-bg); stroke-width: 1.6; transition: all 0.12s; }}
  .log-node.step-100 .node-box {{ stroke: #38bdf8; stroke-width: 2.2; }}
  .log-node.step-400 .node-box {{ stroke: #10b981; stroke-width: 2.2; }}
  .log-node.step-200 .node-box {{ stroke: #60a5fa; stroke-dasharray: 4 2; }}
  .log-node.step-300 .node-box {{ stroke: #34d399; stroke-dasharray: 4 2; }}
  .log-node.is-err .node-box {{ fill: rgba(239, 68, 68, 0.16); stroke: #ef4444; }}
  .log-node.is-root .node-box {{ fill: rgba(239, 68, 68, 0.34); stroke: #ef4444; stroke-width: 2.8; }}
  .log-node:hover .node-box, .log-node.selected .node-box {{ stroke: #facc15; stroke-width: 2.8; }}
  .node-main {{ fill: var(--text); font-size: 10.5px; font-weight: 800; }}
  .node-sub {{ fill: var(--muted); font-size: 9.5px; font-family: ui-monospace, monospace; }}

  .hop-link {{ cursor: pointer; }}
  .hop-link.selected line {{ stroke-width: 3.6; }}
  .hop-text {{ fill: #ffffff; font-size: 9px; font-weight: 800; font-family: ui-monospace, monospace; }}

  .chip-wrap {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .chip {{ border: none; border-radius: 6px; padding: 5px 8px; font-size: 11px; font-weight: 700; cursor: pointer; color: #fff; }}
  .chip.req {{ background: #2563eb; }} .chip.res {{ background: #059669; }} .chip.err {{ background: #dc2626; }} .chip.diff {{ background: #d97706; }}

  .inspector {{ position: sticky; top: 14px; }}
  .insp-head {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 10px; }}
  .insp-title {{ font-size: 13.5px; font-weight: 800; color: var(--accent); }}
  .tabs {{ display: flex; gap: 6px; margin-bottom: 10px; flex-wrap: wrap; }}
  .tab {{ border: 1px solid var(--border); background: var(--surface2); color: var(--text); padding: 5px 9px; border-radius: 7px; font-size: 11.5px; font-weight: 700; cursor: pointer; }}
  .tab.active {{ background: var(--accent); color: #0b1120; border-color: var(--accent); }}
  .insp-meta {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 6px; margin-bottom: 10px; font-size: 11.5px; }}
  .meta-item {{ background: var(--surface2); border: 1px solid var(--border); border-radius: 7px; padding: 6px 9px; }}
  .meta-item span {{ display: block; font-size: 10px; color: var(--muted); }}
  pre.code-box {{ margin: 0; padding: 12px; border-radius: 10px; background: var(--code-bg); color: #e2e8f0; font-family: ui-monospace, Menlo, monospace; font-size: 11.8px; line-height: 1.5; max-height: 520px; overflow: auto; white-space: pre-wrap; word-break: break-all; border: 1px solid var(--border); }}
  .diff-table {{ width: 100%; border-collapse: collapse; font-size: 11.8px; font-family: ui-monospace, Menlo, monospace; }}
  .diff-table th, .diff-table td {{ border: 1px solid var(--border); padding: 6px 8px; text-align: left; vertical-align: top; word-break: break-all; }}
  .diff-table th {{ background: var(--surface2); font-family: sans-serif; font-size: 11px; }}
  .diff-row-CHANGED {{ background: rgba(245, 158, 11, 0.20); }}
  .diff-row-DROPPED_AT_RECEIVER {{ background: rgba(239, 68, 68, 0.20); }}
  .diff-row-ADDED_AT_RECEIVER {{ background: rgba(56, 189, 248, 0.16); }}
  .diff-badge {{ font-size: 10px; font-weight: 800; padding: 2px 6px; border-radius: 5px; }}
  .diff-badge.SAME {{ background: rgba(16,185,129,0.2); color: #34d399; }}
  .diff-badge.CHANGED {{ background: rgba(245,158,11,0.3); color: #fbbf24; }}
  .diff-badge.DROPPED_AT_RECEIVER {{ background: rgba(239,68,68,0.3); color: #f87171; }}
  .diff-badge.ADDED_AT_RECEIVER {{ background: rgba(56,189,248,0.3); color: #38bdf8; }}
</style>
</head>
<body>
<div class="wrap">
  <header class="topbar">
    <div class="title-box">
      <h1>GUID 거래 로그 추적 · MCI/EAI 직사각형 도식 &amp; 200↔100 비교 리포트</h1>
      <div class="sub">GUID: {html_lib.escape(guid)} · tx_key(33): {html_lib.escape(tx_key)}</div>
    </div>
    <div class="controls">
      <button type="button" class="btn" onclick="window.__toggleTheme()">다크 / 라이트 전환</button>
    </div>
  </header>

  <section class="kpis">
    <div class="kpi"><div class="k">거래 일자 (guid[6:14])</div><div class="v">{html_lib.escape(guid_date)}</div></div>
    <div class="kpi"><div class="k">본 거래코드</div><div class="v">{html_lib.escape(tx_code)}</div></div>
    <div class="kpi"><div class="k">인터페이스 구성</div><div class="v">MCI(채널) · EAI(내부)</div></div>
    <div class="kpi"><div class="k">수집 스냅샷 / 홉 수</div><div class="v">{len(normalized_logs)}건 / {len(hop_pairs)} 홉</div></div>
    <div class="kpi"><div class="k">거래 상태 ({total_ms}ms)</div><div class="v {'err' if has_error else 'ok'}">{'장애 (' + str(error_analysis.get('error_code')) + ')' if has_error else '정상 완료'}</div></div>
  </section>

  {status_banner}

  <div class="main-grid">
    <div>
      <section class="panel">
        <div class="panel-title">
          <span>서버별 직사각형 흐름도 (100/400 본요청·응답 1세트 · 200/300 다중 하위호출)</span>
          <span class="panel-hint">노드 클릭 → 개별 JSON / 화살표(200→100) 클릭 → 송수신 Diff 비교</span>
        </div>
        <div class="legend-bar">
          <span><i class="legend-dot" style="background:#0e7490"></i>MCI (채널↔내부)</span>
          <span><i class="legend-dot" style="background:#b45309"></i>EAI (내부↔내부·대외)</span>
          <span><i class="legend-dot" style="background:#38bdf8"></i>100/400 본요청·응답(실선)</span>
          <span><i class="legend-dot" style="background:#60a5fa"></i>200/300 다중 하위호출(점선)</span>
          <span><i class="legend-dot" style="background:#f59e0b"></i>200↔100 필드차이(DIFF!)</span>
          <span><i class="legend-dot" style="background:#ef4444"></i>에러 / ★ROOT</span>
        </div>
        {flow_diagram_svg}
      </section>

      <section class="panel" style="margin-top:14px;">
        <div class="panel-title">
          <span>200↔100 / 400↔300 송수신 구간 비교 바로가기</span>
          <span class="panel-hint">버튼 클릭 시 우측에 송신(200) vs 수신(100) 필드 Diff 표시</span>
        </div>
        <div class="chip-wrap">{hop_summary_html}</div>
      </section>
    </div>

    <aside class="panel inspector">
      <div class="insp-head">
        <div id="insp-title" class="insp-title">구간 인스펙터</div>
        <span id="insp-badge" class="pill ok">정상</span>
      </div>
      <div id="insp-meta" class="insp-meta"></div>
      <div class="tabs">
        <button type="button" class="tab active" data-tab="parsed" onclick="window.__setTab('parsed')">파싱 JSON</button>
        <button type="button" class="tab" data-tab="diff" onclick="window.__setTab('diff')">200↔100 비교(Diff)</button>
        <button type="button" class="tab" data-tab="header" onclick="window.__setTab('header')">700B 헤더</button>
        <button type="button" class="tab" data-tab="raw" onclick="window.__setTab('raw')">원문</button>
      </div>
      <div id="insp-body"></div>
    </aside>
  </div>
</div>

<script>
(function() {{
  const LOGS = {logs_json};
  const HOPS = {hops_json};
  let currentLogIdx = {default_idx};
  let currentHopIdx = LOGS[{default_idx}] ? LOGS[{default_idx}].linkedHopIdx : 0;
  let currentTab = 'parsed';

  function esc(v) {{
    return String(v === undefined || v === null ? '(없음)' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }}

  function render() {{
    document.querySelectorAll('#guid-rect-svg .log-node').forEach(el => {{
      const idx = Number(el.dataset.idx);
      const inHop = currentTab === 'diff' && HOPS[currentHopIdx] &&
        (HOPS[currentHopIdx].sender_idx === idx || HOPS[currentHopIdx].receiver_idx === idx);
      el.classList.toggle('selected', idx === currentLogIdx || inHop);
    }});
    document.querySelectorAll('#guid-rect-svg .hop-link').forEach(el => {{
      el.classList.toggle('selected', Number(el.dataset.hop) === currentHopIdx);
    }});
    document.querySelectorAll('.tab[data-tab]').forEach(el => {{
      el.classList.toggle('active', el.dataset.tab === currentTab);
    }});

    const item = LOGS[currentLogIdx];
    const hop = HOPS[currentHopIdx];
    const titleEl = document.getElementById('insp-title');
    const badgeEl = document.getElementById('insp-badge');
    const metaEl = document.getElementById('insp-meta');
    const bodyEl = document.getElementById('insp-body');

    if (currentTab === 'diff' && hop) {{
      const sLog = LOGS[hop.sender_idx];
      const rLog = LOGS[hop.receiver_idx];
      titleEl.textContent = '구간 비교: ' + hop.label;
      badgeEl.textContent = hop.has_diff ? ('필드 차이 ' + hop.diff_count + '건') : '모든 필드 일치';
      badgeEl.className = 'pill ' + (hop.has_error ? 'err' : (hop.has_diff ? 'diff' : 'ok'));

      metaEl.innerHTML =
        '<div class="meta-item"><span>송신측 (' + sLog.header_700B.step_code + ')</span><b>' + sLog.header_700B.source_system + ' (' + sLog.body_format + ')</b></div>' +
        '<div class="meta-item"><span>수신측 (' + rLog.header_700B.step_code + ')</span><b>' + rLog.header_700B.source_system + ' (' + rLog.body_format + ')</b></div>';

      let rows = hop.diffs.map(d =>
        '<tr class="diff-row-' + d.status + '">' +
        '<td><b>' + esc(d.field) + '</b></td>' +
        '<td>' + esc(d.sender) + '</td>' +
        '<td>' + esc(d.receiver) + '</td>' +
        '<td><span class="diff-badge ' + d.status + '">' + esc(d.status) + '</span></td>' +
        '</tr>'
      ).join('');
      bodyEl.innerHTML =
        '<table class="diff-table"><thead><tr><th>필드</th><th>송신 ' + sLog.header_700B.source_system + '(' + sLog.header_700B.step_code + ')</th><th>수신 ' + rLog.header_700B.source_system + '(' + rLog.header_700B.step_code + ')</th><th>판정</th></tr></thead><tbody>' +
        rows + '</tbody></table>' +
        '<div style="margin-top:10px;font-size:11.5px;color:var(--muted);">* 송신측 원문(' + sLog.body_format + '): <code>' + esc(sLog.raw_body) + '</code><br/>* 수신측 원문(' + rLog.body_format + '): <code>' + esc(rLog.raw_body) + '</code></div>';
      return;
    }}

    if (!item) return;
    const h = item.header_700B;
    titleEl.textContent = h.source_system + ' · ' + h.step_label + (h.call_seq ? (' #' + h.call_seq) : '');
    badgeEl.textContent = item.role;
    badgeEl.className = 'pill ' + (item.isError ? 'err' : 'ok');

    metaEl.innerHTML =
      '<div class="meta-item"><span>구간 방향 (hop: ' + h.hop_id + ')</span><b>' + h.from_system + ' → ' + h.to_system + '</b></div>' +
      '<div class="meta-item"><span>역할 / 원문포맷</span><b>' + h.system_role + ' · ' + item.body_format + '</b></div>' +
      '<div class="meta-item"><span>경로번호 / 소요시간</span><b>' + String(h.seq_no).padStart(3, '0') + ' · ' + h.elapsed_ms + 'ms</b></div>' +
      '<div class="meta-item"><span>에러 코드</span><b style="color:' + (h.error_code ? '#f87171' : '#34d399') + '">' + (h.error_code || 'OK') + '</b></div>';

    let content = '';
    if (currentTab === 'parsed') {{
      content = JSON.stringify({{
        body_format: item.body_format,
        parsed_body_json: item.parsed_body_json,
        ...(item.isError ? {{ error_code: h.error_code, error_message: h.error_message, wiki_hits: item.wiki_hits }} : {{}})
      }}, null, 2);
    }} else if (currentTab === 'header') {{
      content = JSON.stringify(h, null, 2);
    }} else {{
      content = '/* 원문 포맷: ' + item.body_format + ' */\\n' + item.raw_body;
    }}
    bodyEl.innerHTML = '<pre class="code-box">' + esc(content) + '</pre>';
  }}

  window.__selectLog = function(idx) {{
    currentLogIdx = idx;
    if (LOGS[idx] && LOGS[idx].linkedHopIdx >= 0) currentHopIdx = LOGS[idx].linkedHopIdx;
    if (currentTab === 'diff') currentTab = 'parsed';
    render();
  }};
  window.__selectHop = function(hopIdx) {{
    currentHopIdx = hopIdx;
    if (HOPS[hopIdx]) currentLogIdx = HOPS[hopIdx].sender_idx;
    currentTab = 'diff';
    render();
  }};
  window.__setTab = function(tab) {{
    currentTab = tab;
    render();
  }};
  window.__toggleTheme = function() {{
    const html = document.documentElement;
    html.setAttribute('data-theme', html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark');
  }};

  render();
}})();
</script>
</body>
</html>
"""
