"""줌/팬 전체 캔버스 직사각형 도식화 + 100개 필드 전문 슬라이드 인스펙터 HTML 렌더러.

UX/UI 고도화 핵심:
1. 도식화가 작아지지 않도록 인스펙터를 슬라이드-오버 드로어로 분리 → 기본 로드 시 캔버스 100% 전체 폭 사용
2. 마우스 휠 줌 / 드래그 팬 / +/- / 1:1 / 화면맞춤 툴바로 가독성 항상 확보
3. 상단 텍스트·배너 다이어트 (44px 1줄 툴바 + 클릭 시 펼쳐지는 원인/위키 팝오버)
4. 100개 이상 전문 필드를 고려한 인스펙터:
   - 실시간 검색(필드명·한글설명·값), 카테고리 필터 칩(핵심/채널/계좌/금액/인증/원장/제어), 빈 값 숨기기
   - 200↔100 Diff 탭은 기본 '차이만 보기' ON (100개 중 변경/누락 2건 즉시 노출) + 전체 비교 토글
   - '넓게 보기' 버튼으로 100개 필드 테이블을 광폭 모드로 쾌적하게 조회
"""

import html as html_lib
import json

from src.mocks.telegram_spec import FIELD_META
from src.schemas import UnifiedLog

SYSTEM_ORDER = ["CHANNEL", "MCI", "CORE_A", "EAI", "CORE_B"]
SYSTEM_META = {
    "CHANNEL": ("채널", "JSON", "role-channel"),
    "MCI": ("채널↔내부 I/F", "XML · MCI", "role-mci"),
    "CORE_A": ("내부서버 A", "FLAT · 다중 200/300", "role-internal"),
    "EAI": ("내부↔내부·대외", "XML · EAI", "role-eai"),
    "CORE_B": ("계정계 원장 B", "FLAT", "role-internal"),
}


def build_rectangular_flow_svg(logs: list[UnifiedLog], hop_pairs: list[dict]) -> str:
    """5개 서버 직사각형 박스 + 내부 100/200/300/400 블록 + 수평 홉 화살표 SVG를 가독성 높은 크기로 생성합니다."""
    col_w = 192
    col_gap = 48
    margin_x = 24
    top_y = 18
    header_h = 54
    row_h = 58
    box_start_y = top_y + header_h + 16

    num_rows = max(len(hop_pairs), 1)
    rect_h = header_h + 16 + num_rows * row_h + 18
    svg_w = margin_x * 2 + len(SYSTEM_ORDER) * col_w + (len(SYSTEM_ORDER) - 1) * col_gap
    svg_h = top_y + rect_h + 56

    col_x = {name: margin_x + i * (col_w + col_gap) for i, name in enumerate(SYSTEM_ORDER)}
    first_err_idx = next((i for i, l in enumerate(logs) if l["error_code"]), -1)

    parts = [
        f'<svg id="guid-rect-svg" viewBox="0 0 {svg_w} {svg_h}" width="{svg_w}" height="{svg_h}" data-w="{svg_w}" data-h="{svg_h}" xmlns="http://www.w3.org/2000/svg">',
        "<defs>",
        '<marker id="arr-req" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#3b82f6"/></marker>',
        '<marker id="arr-res" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#10b981"/></marker>',
        '<marker id="arr-err" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#ef4444"/></marker>',
        '<marker id="arr-diff" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#f59e0b"/></marker>',
        "</defs>",
    ]

    # 1. 서버 직사각형 박스 컨테이너
    for name in SYSTEM_ORDER:
        x = col_x[name]
        subtitle, fmt_tag, role_cls = SYSTEM_META[name]
        parts.append(f'<g class="srv-container {role_cls}">')
        parts.append(f'<rect class="srv-rect" x="{x}" y="{top_y}" width="{col_w}" height="{rect_h}" rx="12"/>')
        parts.append(f'<rect class="srv-head" x="{x}" y="{top_y}" width="{col_w}" height="{header_h}" rx="12"/>')
        parts.append(f'<rect class="srv-head-sq" x="{x}" y="{top_y + header_h - 12}" width="{col_w}" height="12"/>')
        parts.append(f'<text class="srv-title" x="{x + col_w/2}" y="{top_y + 23}" text-anchor="middle">{name}</text>')
        parts.append(f'<text class="srv-sub" x="{x + col_w/2}" y="{top_y + 42}" text-anchor="middle">{html_lib.escape(subtitle)} · {html_lib.escape(fmt_tag)}</text>')
        parts.append("</g>")

    # 2. 매 홉 송수신 100/200/300/400 박스 & 수평 화살표
    node_pad = 13
    node_w = col_w - node_pad * 2
    node_h = 42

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

        for idx, lg in ((s_idx, s_log), (r_idx, r_log)):
            bx = col_x[lg["source_system"]] + node_pad
            step = lg["step_code"]
            is_root = idx == first_err_idx
            is_node_err = bool(lg["error_code"])
            step_cls = f"step-{step}"
            extra = " is-root" if is_root else (" is-err" if is_node_err else "")
            call_tag = f" #{lg['call_seq']}" if lg["call_seq"] > 0 else ""
            kind_txt = {100: "본요청", 200: "송신", 300: "수신응답", 400: "본응답"}[step]
            top_txt = f"{step} {kind_txt}{call_tag}" + (" ★ROOT" if is_root else "")
            sub_txt = f"{lg['tx_code']} · {lg['elapsed_ms']}ms" + (f" · {lg['error_code']}" if is_node_err else "")

            parts.append(f'<g class="log-node {step_cls}{extra}" data-idx="{idx}" onclick="window.__selectLog({idx})">')
            parts.append(f'<rect class="node-box" x="{bx}" y="{y}" width="{node_w}" height="{node_h}" rx="8"/>')
            parts.append(f'<text class="node-main" x="{bx + node_w/2}" y="{y + 18}" text-anchor="middle">{html_lib.escape(top_txt)}</text>')
            parts.append(f'<text class="node-sub" x="{bx + node_w/2}" y="{y + 33}" text-anchor="middle">{html_lib.escape(sub_txt)}</text>')
            parts.append("</g>")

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
        show_diff_pill = has_diff and is_req

        parts.append(f'<g class="hop-link {"has-diff" if has_diff else ""} {"is-err" if is_err else ""}" data-hop="{row_idx}" onclick="window.__selectHop({row_idx})">')
        parts.append(f'<line x1="{ax1}" y1="{cy}" x2="{ax2}" y2="{cy}" stroke="transparent" stroke-width="14"/>')
        parts.append(f'<line x1="{ax1}" y1="{cy}" x2="{ax2}" y2="{cy}" stroke="{stroke}" stroke-width="2.5"{dash} marker-end="{marker}"/>')
        if show_diff_pill:
            pill_w = 50
            parts.append(f'<rect class="hop-pill" x="{mid_x - pill_w/2}" y="{cy - 19}" width="{pill_w}" height="16" rx="8" fill="{stroke}"/>')
            parts.append(f'<text class="hop-text" x="{mid_x}" y="{cy - 8}" text-anchor="middle">DIFF!</text>')
        parts.append("</g>")

    parts.append("</svg>")
    return "".join(parts)


def build_hop_table_html(hop_pairs: list[dict]) -> str:
    """홉 빠른 점프 드롭다운 메뉴 항목을 생성합니다."""
    items = []
    for i, hop in enumerate(hop_pairs):
        is_req = hop["kind"] == "REQ_200_TO_100"
        dot_cls = "err" if hop["has_error"] else ("diff" if hop["has_diff"] and is_req else ("req" if is_req else "res"))
        diff_txt = f"차이 {hop['diff_count']}" if hop["diff_count"] > 0 else "일치"
        items.append(
            f'<button type="button" class="hop-menu-item" onclick="window.__selectHop({i}); window.__closePopovers()">'
            f'<span class="dot {dot_cls}"></span>'
            f'<span class="hm-lbl">#{i+1} {html_lib.escape(hop["label"])}</span>'
            f'<span class="hm-tag {dot_cls}">{diff_txt}</span>'
            f'</button>'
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
    total_ms = max((l["elapsed_ms"] or 0 for l in normalized_logs), default=0)
    has_error = bool(error_analysis.get("found"))
    req_diff_hops = [i for i, h in enumerate(hop_pairs) if h["kind"] == "REQ_200_TO_100" and h["has_diff"]]

    log_payloads = []
    for i, l in enumerate(normalized_logs):
        if i == first_err_idx:
            role = "★ ROOT"
        elif l["error_code"]:
            role = "전파"
        else:
            role = "정상"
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
    field_meta_json = json.dumps(FIELD_META, ensure_ascii=False).replace("</", "<\\/")

    # 장애 시 컴팩트 팝오버용 위키/원인 HTML
    diag_popover_html = ""
    if has_error:
        wiki_items = "".join(
            f'<div class="wiki-row"><b>[{html_lib.escape(h["id"])}] {html_lib.escape(h["title"])}</b>'
            f'<div class="wiki-res">{html_lib.escape(h["resolution"])}</div></div>'
            for h in error_analysis.get("wiki_hits", [])
        )
        llm_diag = error_analysis.get("llm_diagnosis") or ""
        llm_diag_html = (
            f'<div class="diag-kv"><b>✦ Claude AI 진단</b><span style="white-space:pre-line;">{html_lib.escape(str(llm_diag))}</span></div>'
            if llm_diag else ""
        )
        diag_popover_html = f"""
        <div id="diag-popover" class="popover diag-pop">
          <div class="pop-head">
            <span>★ 장애 원인 요약</span>
            <button type="button" class="icon-btn" onclick="window.__closePopovers()">✕</button>
          </div>
          <div class="pop-body">
            {llm_diag_html}
            <div class="diag-kv"><b>최초 발생</b><span>{html_lib.escape(str(error_analysis['error_server']))} [{html_lib.escape(str(error_analysis['first_error_step']))}] · <code>{html_lib.escape(str(error_analysis['error_code']))}</code></span></div>
            <div class="diag-kv"><b>사유</b><span>{html_lib.escape(str(error_analysis['error_message']))}</span></div>
            <div class="diag-kv"><b>전파 경로</b><span class="mono">{html_lib.escape(str(error_analysis['propagation_path']))}</span></div>
            {wiki_items}
          </div>
        </div>
        """

    status_chip = (
        f'<span class="status-pill err">★ {html_lib.escape(str(error_analysis.get("error_code")))} · {html_lib.escape(str(error_analysis.get("error_server")))}</span>'
        if has_error
        else '<span class="status-pill ok">✓ 정상 완료</span>'
    )
    root_btn = (
        f'<button type="button" class="tb-btn err" onclick="window.__selectLog({first_err_idx})">★ ROOT</button>'
        if has_error else ""
    )
    diff_btn = (
        f'<button type="button" class="tb-btn warn" onclick="window.__selectHop({req_diff_hops[0]})">⚠ DIFF! ({hop_pairs[req_diff_hops[0]]["diff_count"]})</button>'
        if req_diff_hops else ""
    )
    diag_btn = (
        '<button type="button" class="tb-btn" onclick="window.__togglePopover(\'diag-popover\')">원인·위키</button>'
        if has_error else ""
    )

    return f"""<!DOCTYPE html>
<html lang="ko" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>GUID Trace — {html_lib.escape(guid)}</title>
<style>
  :root {{
    --bg: #090e1a; --surface: #111827; --surface2: #182235; --border: #24324a; --border-hi: #354a6d;
    --text: #e6edf7; --muted: #8b9bb7; --accent: #38bdf8;
    --svg-bg: #0b1222; --srv-bg: #111c33; --srv-border: #2c3f61; --node-bg: #172540; --code-bg: #070b14;
    --grid-dot: rgba(148, 163, 184, 0.12);
    --drawer-shadow: -12px 0 36px rgba(0, 0, 0, 0.55);
  }}
  html[data-theme="light"] {{
    --bg: #f1f5f9; --surface: #ffffff; --surface2: #f8fafc; --border: #d5dfec; --border-hi: #94a3b8;
    --text: #0f172a; --muted: #475569; --accent: #0284c7;
    --svg-bg: #f8fafc; --srv-bg: #ffffff; --srv-border: #cbd5e1; --node-bg: #f1f5f9; --code-bg: #0f172a;
    --grid-dot: rgba(15, 23, 42, 0.08);
    --drawer-shadow: -12px 0 32px rgba(15, 23, 42, 0.16);
  }}

  * {{ box-sizing: border-box; }}
  html, body {{ height: 100%; margin: 0; overflow: hidden; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans KR", sans-serif;
    background: var(--bg); color: var(--text);
    display: flex; flex-direction: column;
  }}

  /* 1줄 컴팩트 상단 툴바 (44px) */
  .toolbar {{
    height: 44px; flex-shrink: 0;
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 0 12px; background: var(--surface); border-bottom: 1px solid var(--border);
    z-index: 20; overflow-x: auto;
  }}
  .tb-group {{ display: flex; align-items: center; gap: 6px; flex-shrink: 0; }}
  .status-pill {{
    font-size: 11px; font-weight: 800; padding: 3px 9px; border-radius: 999px; color: #fff; white-space: nowrap;
  }}
  .status-pill.err {{ background: #dc2626; }}
  .status-pill.ok {{ background: #059669; }}
  .meta-chip {{
    font-size: 11px; color: var(--muted); font-family: ui-monospace, Menlo, monospace; white-space: nowrap;
    padding: 2px 7px; border-radius: 6px; background: var(--surface2); border: 1px solid var(--border);
  }}
  .tb-btn {{
    border: 1px solid var(--border); background: var(--surface2); color: var(--text);
    height: 28px; padding: 0 9px; border-radius: 7px; font-size: 11.5px; font-weight: 600;
    cursor: pointer; white-space: nowrap; transition: border-color .12s, background .12s;
  }}
  .tb-btn:hover {{ border-color: var(--accent); }}
  .tb-btn.err {{ background: rgba(220,38,38,.18); border-color: rgba(239,68,68,.55); color: #fca5a5; }}
  .tb-btn.warn {{ background: rgba(217,119,6,.20); border-color: rgba(245,158,11,.6); color: #fcd34d; }}
  html[data-theme="light"] .tb-btn.err {{ color: #b91c1c; }}
  html[data-theme="light"] .tb-btn.warn {{ color: #b45309; }}

  .zoom-box {{
    display: inline-flex; align-items: center; background: var(--surface2);
    border: 1px solid var(--border); border-radius: 7px; overflow: hidden; height: 28px;
  }}
  .zoom-box button {{
    border: none; background: transparent; color: var(--text); padding: 0 8px; height: 100%;
    font-size: 12px; font-weight: 700; cursor: pointer;
  }}
  .zoom-box button:hover {{ background: rgba(56,189,248,.14); color: var(--accent); }}
  .zoom-pct {{
    font-size: 11px; font-family: ui-monospace, Menlo, monospace; color: var(--muted);
    min-width: 40px; text-align: center; border-left: 1px solid var(--border); border-right: 1px solid var(--border);
    line-height: 28px;
  }}

  /* 100% 전체 캔버스 스테이지 (줌 & 드래그 팬) */
  .stage {{
    flex: 1; min-height: 0; position: relative; overflow: hidden;
    background-color: var(--svg-bg);
    background-image: radial-gradient(var(--grid-dot) 1px, transparent 1px);
    background-size: 18px 18px;
    cursor: grab; user-select: none;
  }}
  .stage.panning {{ cursor: grabbing; }}
  .canvas-transform {{
    position: absolute; top: 0; left: 0; transform-origin: 0 0; will-change: transform;
  }}

  /* SVG 스타일 */
  #guid-rect-svg {{ display: block; }}
  .srv-rect {{ fill: var(--srv-bg); stroke: var(--srv-border); stroke-width: 1.5; }}
  .srv-title {{ fill: #ffffff; font-size: 14px; font-weight: 800; letter-spacing: -0.01em; }}
  .srv-sub {{ fill: #dbeafe; font-size: 10.5px; font-weight: 500; opacity: 0.9; }}
  .role-channel .srv-head, .role-channel .srv-head-sq {{ fill: #334155; }}
  .role-mci .srv-head, .role-mci .srv-head-sq {{ fill: #0e7490; }}
  .role-internal .srv-head, .role-internal .srv-head-sq {{ fill: #3730a3; }}
  .role-eai .srv-head, .role-eai .srv-head-sq {{ fill: #b45309; }}

  .log-node {{ cursor: pointer; }}
  .log-node .node-box {{ fill: var(--node-bg); stroke-width: 1.8; transition: stroke .12s, fill .12s; }}
  .log-node.step-100 .node-box {{ stroke: #38bdf8; stroke-width: 2.2; }}
  .log-node.step-400 .node-box {{ stroke: #10b981; stroke-width: 2.2; }}
  .log-node.step-200 .node-box {{ stroke: #60a5fa; stroke-dasharray: 4 2; }}
  .log-node.step-300 .node-box {{ stroke: #34d399; stroke-dasharray: 4 2; }}
  .log-node.is-err .node-box {{ fill: rgba(239, 68, 68, 0.16); stroke: #ef4444; }}
  .log-node.is-root .node-box {{ fill: rgba(239, 68, 68, 0.34); stroke: #ef4444; stroke-width: 2.8; }}
  .log-node:hover .node-box, .log-node.selected .node-box {{ stroke: #facc15; stroke-width: 3; }}
  .node-main {{ fill: var(--text); font-size: 11.5px; font-weight: 800; }}
  .node-sub {{ fill: var(--muted); font-size: 10px; font-family: ui-monospace, Menlo, monospace; }}

  .hop-link {{ cursor: pointer; }}
  .hop-link:hover line, .hop-link.selected line {{ stroke-width: 3.8; }}
  .hop-text {{ fill: #ffffff; font-size: 9.5px; font-weight: 800; font-family: ui-monospace, Menlo, monospace; }}

  /* 하단 미니 범례 필 (우측 하단 여백에 배치해 좌측 CHANNEL 300 박스와 겹침 방지) */
  .legend-float {{
    position: absolute; right: 14px; bottom: 10px; z-index: 10;
    display: flex; flex-wrap: wrap; align-items: center; gap: 10px;
    padding: 5px 11px; border-radius: 999px;
    background: var(--surface); border: 1px solid var(--border);
    font-size: 10.5px; color: var(--muted); opacity: 0.92; pointer-events: none;
  }}
  .lg-dot {{ display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 4px; vertical-align: middle; }}

  /* 팝오버 (홉 목록 / 장애 원인) */
  .popover {{
    display: none; position: absolute; top: 50px; right: 12px; z-index: 30;
    width: min(380px, calc(100vw - 24px)); max-height: 70vh;
    background: var(--surface); border: 1px solid var(--border-hi); border-radius: 12px;
    box-shadow: 0 16px 38px rgba(0,0,0,0.45); overflow: hidden; flex-direction: column;
  }}
  .popover.open {{ display: flex; }}
  .pop-head {{
    display: flex; justify-content: space-between; align-items: center;
    padding: 9px 12px; border-bottom: 1px solid var(--border); font-size: 12px; font-weight: 800;
  }}
  .pop-body {{ padding: 8px; overflow-y: auto; display: flex; flex-direction: column; gap: 6px; }}
  .hop-menu-item {{
    width: 100%; border: 1px solid var(--border); background: var(--surface2); color: var(--text);
    border-radius: 8px; padding: 7px 9px; font-size: 11.5px; cursor: pointer;
    display: flex; align-items: center; gap: 8px; text-align: left;
  }}
  .hop-menu-item:hover {{ border-color: var(--accent); }}
  .hop-menu-item .dot {{ width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }}
  .dot.req {{ background: #3b82f6; }} .dot.res {{ background: #10b981; }} .dot.diff {{ background: #f59e0b; }} .dot.err {{ background: #ef4444; }}
  .hm-lbl {{ flex: 1; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .hm-tag {{ font-size: 10px; font-weight: 800; padding: 2px 6px; border-radius: 999px; }}
  .hm-tag.diff {{ background: rgba(245,158,11,.22); color: #fbbf24; }}
  .hm-tag.err {{ background: rgba(239,68,68,.22); color: #f87171; }}
  .hm-tag.req, .hm-tag.res {{ background: var(--surface); color: var(--muted); }}

  .diag-kv {{ font-size: 12px; padding: 6px 8px; border-radius: 7px; background: var(--surface2); }}
  .diag-kv b {{ display: block; font-size: 10.5px; color: var(--muted); margin-bottom: 2px; }}
  .diag-kv .mono {{ font-family: ui-monospace, Menlo, monospace; font-size: 11px; word-break: break-word; }}
  .wiki-row {{ font-size: 11.5px; padding: 7px 8px; border-radius: 7px; border: 1px solid var(--border); background: var(--surface2); }}
  .wiki-res {{ margin-top: 4px; color: var(--accent); font-weight: 600; }}

  /* 슬라이드-오버 100개 필드 전문 인스펙터 드로어 */
  .drawer {{
    position: absolute; top: 0; right: 0; bottom: 0; z-index: 25;
    width: min(540px, 92vw);
    background: var(--surface); border-left: 1px solid var(--border-hi);
    box-shadow: var(--drawer-shadow);
    display: flex; flex-direction: column;
    transform: translateX(102%); transition: transform 0.2s ease, width 0.2s ease;
  }}
  .drawer.open {{ transform: translateX(0); }}
  .drawer.wide {{ width: min(920px, 96vw); }}

  .dr-head {{
    padding: 10px 14px; border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-shrink: 0;
  }}
  .dr-title-wrap {{ min-width: 0; display: flex; align-items: center; gap: 8px; }}
  .dr-title {{ font-size: 13.5px; font-weight: 800; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .dr-actions {{ display: flex; align-items: center; gap: 5px; flex-shrink: 0; }}
  .icon-btn {{
    border: 1px solid var(--border); background: var(--surface2); color: var(--text);
    height: 26px; padding: 0 8px; border-radius: 6px; font-size: 11px; font-weight: 700; cursor: pointer;
  }}
  .icon-btn:hover {{ border-color: var(--accent); }}

  .dr-meta {{
    padding: 7px 14px; background: var(--surface2); border-bottom: 1px solid var(--border);
    display: flex; flex-wrap: wrap; gap: 6px 12px; font-size: 11px; color: var(--muted); flex-shrink: 0;
  }}
  .dr-meta b {{ color: var(--text); font-weight: 700; }}

  .dr-tabs {{
    padding: 8px 14px 0; border-bottom: 1px solid var(--border);
    display: flex; gap: 4px; flex-shrink: 0; overflow-x: auto;
  }}
  .tab {{
    border: none; background: transparent; color: var(--muted);
    padding: 7px 10px; font-size: 12px; font-weight: 700; cursor: pointer;
    border-bottom: 2px solid transparent; white-space: nowrap;
  }}
  .tab:hover {{ color: var(--text); }}
  .tab.active {{ color: var(--accent); border-bottom-color: var(--accent); }}
  .tab-badge {{
    display: inline-block; margin-left: 4px; font-size: 10px; padding: 1px 5px; border-radius: 999px;
    background: var(--surface2); color: var(--muted); font-family: ui-monospace, Menlo, monospace;
  }}
  .tab-badge.warn {{ background: rgba(245,158,11,.25); color: #fbbf24; }}

  /* 100개 필드 검색/필터 툴바 */
  .field-controls {{
    padding: 9px 14px; border-bottom: 1px solid var(--border); background: var(--surface);
    display: flex; flex-direction: column; gap: 7px; flex-shrink: 0;
  }}
  .field-controls.hidden {{ display: none; }}
  .search-row {{ display: flex; align-items: center; gap: 8px; }}
  .search-input {{
    flex: 1; min-width: 0; height: 30px; padding: 0 10px; border-radius: 7px;
    border: 1px solid var(--border-hi); background: var(--surface2); color: var(--text);
    font-size: 12px; outline: none;
  }}
  .search-input:focus {{ border-color: var(--accent); }}
  .match-count {{ font-size: 11px; font-family: ui-monospace, Menlo, monospace; color: var(--muted); white-space: nowrap; }}
  .toggle-lbl {{
    display: inline-flex; align-items: center; gap: 4px; font-size: 11px; color: var(--text);
    cursor: pointer; white-space: nowrap; user-select: none;
  }}
  .cat-bar {{ display: flex; gap: 5px; overflow-x: auto; padding-bottom: 2px; }}
  .cat-chip {{
    border: 1px solid var(--border); background: var(--surface2); color: var(--muted);
    border-radius: 999px; padding: 2px 9px; font-size: 10.5px; font-weight: 700; cursor: pointer; white-space: nowrap;
  }}
  .cat-chip.active {{ background: var(--accent); color: #07111f; border-color: var(--accent); }}

  /* 스크롤 본문 (100개 필드 그리드 테이블) */
  .dr-body {{ flex: 1; min-height: 0; overflow: auto; }}
  .kv-table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  .kv-table thead th {{
    position: sticky; top: 0; z-index: 2;
    background: var(--surface2); color: var(--muted); font-size: 10.5px; font-weight: 700;
    text-align: left; padding: 7px 10px; border-bottom: 1px solid var(--border);
  }}
  .kv-table td {{
    padding: 6px 10px; border-bottom: 1px solid var(--border); vertical-align: middle;
    word-break: break-word;
  }}
  .kv-table tbody tr:hover {{ background: rgba(56, 189, 248, 0.06); }}
  .cat-tag {{
    display: inline-block; font-size: 9.5px; font-weight: 700; padding: 1px 6px; border-radius: 5px;
    background: var(--surface2); border: 1px solid var(--border); color: var(--muted); white-space: nowrap;
  }}
  .f-name {{ font-family: ui-monospace, Menlo, monospace; font-weight: 700; font-size: 11.5px; color: var(--text); }}
  .f-desc {{ display: block; font-size: 10px; color: var(--muted); }}
  .f-val {{
    font-family: ui-monospace, Menlo, monospace; font-size: 11.5px; color: var(--text);
    cursor: pointer;
  }}
  .f-val.empty {{ color: var(--muted); font-style: italic; opacity: 0.65; }}
  .f-val.err-val {{ color: #f87171; font-weight: 700; }}

  .diff-row-CHANGED {{ background: rgba(245, 158, 11, 0.14); }}
  .diff-row-DROPPED_AT_RECEIVER {{ background: rgba(239, 68, 68, 0.16); }}
  .diff-row-ADDED_AT_RECEIVER {{ background: rgba(56, 189, 248, 0.14); }}
  .diff-badge {{ font-size: 9.5px; font-weight: 800; padding: 2px 6px; border-radius: 5px; white-space: nowrap; }}
  .diff-badge.SAME {{ background: rgba(16,185,129,0.16); color: #34d399; }}
  .diff-badge.CHANGED {{ background: rgba(245,158,11,0.28); color: #fbbf24; }}
  .diff-badge.DROPPED_AT_RECEIVER {{ background: rgba(239,68,68,0.28); color: #f87171; }}
  .diff-badge.ADDED_AT_RECEIVER {{ background: rgba(56,189,248,0.28); color: #38bdf8; }}

  pre.code-box {{
    margin: 0; padding: 14px; background: var(--code-bg); color: #e2e8f0;
    font-family: ui-monospace, Menlo, monospace; font-size: 11.5px; line-height: 1.5;
    white-space: pre-wrap; word-break: break-all; min-height: 100%;
  }}
  .empty-rows {{ padding: 28px; text-align: center; font-size: 12px; color: var(--muted); }}
  .toast {{
    position: fixed; bottom: 18px; left: 50%; transform: translateX(-50%); z-index: 60;
    background: #0f172a; color: #f8fafc; border: 1px solid var(--accent);
    padding: 6px 14px; border-radius: 999px; font-size: 11.5px; font-weight: 700;
    opacity: 0; pointer-events: none; transition: opacity .15s;
  }}
  .toast.show {{ opacity: 1; }}
</style>
</head>
<body>
  <header class="toolbar">
    <div class="tb-group">
      {status_chip}
      <span class="meta-chip">{len(normalized_logs)}건 · {len(hop_pairs)}홉 · {total_ms}ms · 100필드</span>
      {root_btn}
      {diff_btn}
      {diag_btn}
    </div>
    <div class="tb-group">
      <button type="button" class="tb-btn" onclick="window.__togglePopover('hop-popover')">홉 목록 ▾</button>
      <div class="zoom-box">
        <button type="button" onclick="window.__zoomStep(-0.12)" title="축소">−</button>
        <span id="zoom-pct" class="zoom-pct">100%</span>
        <button type="button" onclick="window.__zoomStep(0.12)" title="확대">+</button>
        <button type="button" onclick="window.__zoomFit()" title="화면 맞춤">맞춤</button>
        <button type="button" onclick="window.__zoomOne()" title="실제 크기 100%">1:1</button>
      </div>
    </div>
  </header>

  <main id="stage" class="stage">
    <div id="canvas-transform" class="canvas-transform">
      {flow_diagram_svg}
    </div>

    <div class="legend-float">
      <span><i class="lg-dot" style="background:#0e7490"></i>MCI</span>
      <span><i class="lg-dot" style="background:#b45309"></i>EAI</span>
      <span><i class="lg-dot" style="background:#38bdf8"></i>100/400 본요청·응답</span>
      <span><i class="lg-dot" style="background:#60a5fa"></i>200/300 하위호출</span>
      <span><i class="lg-dot" style="background:#f59e0b"></i>DIFF!</span>
      <span><i class="lg-dot" style="background:#ef4444"></i>★ROOT</span>
      <span style="opacity:.75;">· 휠 줌 / 드래그 이동 / 박스 클릭→100필드 인스펙터</span>
    </div>

    <!-- 홉 점프 팝오버 -->
    <div id="hop-popover" class="popover">
      <div class="pop-head">
        <span>200↔100 / 400↔300 홉 비교 ({len(hop_pairs)}개)</span>
        <button type="button" class="icon-btn" onclick="window.__closePopovers()">✕</button>
      </div>
      <div class="pop-body">{hop_summary_html}</div>
    </div>

    {diag_popover_html}

    <!-- 슬라이드-오버 100개 필드 전문 인스펙터 드로어 -->
    <aside id="drawer" class="drawer">
      <div class="dr-head">
        <div class="dr-title-wrap">
          <span id="dr-pill" class="status-pill ok">정상</span>
          <div id="dr-title" class="dr-title">전문 인스펙터</div>
        </div>
        <div class="dr-actions">
          <button type="button" id="btn-wide" class="icon-btn" onclick="window.__toggleWide()">⤢ 넓게</button>
          <button type="button" class="icon-btn" onclick="window.__copyCurrent()">복사</button>
          <button type="button" class="icon-btn" onclick="window.__closeDrawer()">✕</button>
        </div>
      </div>
      <div id="dr-meta" class="dr-meta"></div>
      <div class="dr-tabs">
        <button type="button" class="tab active" data-tab="fields" onclick="window.__setTab('fields')">전문 필드<span id="tb-field-cnt" class="tab-badge">100</span></button>
        <button type="button" class="tab" data-tab="diff" onclick="window.__setTab('diff')">200↔100 Diff<span id="tb-diff-cnt" class="tab-badge">0</span></button>
        <button type="button" class="tab" data-tab="header" onclick="window.__setTab('header')">700B 헤더</button>
        <button type="button" class="tab" data-tab="json" onclick="window.__setTab('json')">JSON</button>
        <button type="button" class="tab" data-tab="raw" onclick="window.__setTab('raw')">원문</button>
      </div>
      <div id="field-controls" class="field-controls">
        <div class="search-row">
          <input id="field-search" class="search-input" type="search" placeholder="필드명 · 한글설명 · 값 검색 (예: timeout, acct, amount, ERR)..." oninput="window.__onFilterChange()" />
          <span id="match-count" class="match-count">100/100</span>
          <label id="lbl-hide-empty" class="toggle-lbl"><input id="chk-hide-empty" type="checkbox" onchange="window.__onFilterChange()" /> 빈 값 숨김</label>
          <label id="lbl-diff-only" class="toggle-lbl" style="display:none;"><input id="chk-diff-only" type="checkbox" checked onchange="window.__onFilterChange()" /> 차이만 보기</label>
        </div>
        <div id="cat-bar" class="cat-bar"></div>
      </div>
      <div id="dr-body" class="dr-body"></div>
    </aside>
  </main>

  <div id="toast" class="toast">복사되었습니다</div>

<script>
(function() {{
  const LOGS = {logs_json};
  const HOPS = {hops_json};
  const FIELD_META = {field_meta_json};
  const CATEGORIES = ['전체', '핵심', '채널', '계좌/고객', '금액/한도', '인증/FDS', '원장/회계', '제어/추적'];

  let currentLogIdx = -1;
  let currentHopIdx = -1;
  let currentTab = 'fields';
  let activeCategory = '전체';
  let scale = 1, panX = 16, panY = 12;
  let isPanning = false, startX = 0, startY = 0;

  const stage = document.getElementById('stage');
  const transformEl = document.getElementById('canvas-transform');
  const svgEl = document.getElementById('guid-rect-svg');
  const svgW = Number(svgEl.dataset.w) || 1192;
  const svgH = Number(svgEl.dataset.h) || 780;
  const drawer = document.getElementById('drawer');

  function esc(v) {{
    return String(v === undefined || v === null ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }}

  function showToast(msg) {{
    const t = document.getElementById('toast');
    t.textContent = msg;
    t.classList.add('show');
    setTimeout(() => t.classList.remove('show'), 1200);
  }}

  function applyTransform() {{
    transformEl.style.transform = `translate(${{panX}}px, ${{panY}}px) scale(${{scale}})`;
    document.getElementById('zoom-pct').textContent = Math.round(scale * 100) + '%';
  }}

  function fitCanvas(minReadable) {{
    const rect = stage.getBoundingClientRect();
    const fitW = (rect.width - 28) / svgW;
    const fitH = (rect.height - 54) / svgH;
    // 기본 로드는 읽기 편한 최소 배율(0.84)을 보장, 명시적 '맞춤' 클릭 시 전체 맞춤
    scale = minReadable ? Math.max(0.84, Math.min(1.05, fitW)) : Math.max(0.45, Math.min(1.1, Math.min(fitW, fitH)));
    const renderedW = svgW * scale;
    panX = renderedW < rect.width ? Math.round((rect.width - renderedW) / 2) : 14;
    panY = 12;
    applyTransform();
  }}

  window.__zoomStep = function(delta) {{
    const rect = stage.getBoundingClientRect();
    const cx = rect.width / 2, cy = rect.height / 2;
    const next = Math.max(0.45, Math.min(2.2, scale + delta));
    const ratio = next / scale;
    panX = cx - (cx - panX) * ratio;
    panY = cy - (cy - panY) * ratio;
    scale = next;
    applyTransform();
  }};
  window.__zoomFit = function() {{ fitCanvas(false); }};
  window.__zoomOne = function() {{
    const rect = stage.getBoundingClientRect();
    scale = 1.0;
    panX = svgW < rect.width ? Math.round((rect.width - svgW) / 2) : 16;
    panY = 12;
    applyTransform();
  }};

  // 마우스 휠 줌 & 드래그 팬
  stage.addEventListener('wheel', function(e) {{
    if (e.target.closest('.drawer') || e.target.closest('.popover')) return;
    e.preventDefault();
    if (e.ctrlKey || e.metaKey || Math.abs(e.deltaY) > 0) {{
      if (e.shiftKey) {{
        panX -= e.deltaY;
        applyTransform();
        return;
      }}
      // 기본 휠은 부드럽게 상하 스크롤(팬), Ctrl/Cmd+휠은 줌
      if (e.ctrlKey || e.metaKey) {{
        const rect = stage.getBoundingClientRect();
        const mx = e.clientX - rect.left, my = e.clientY - rect.top;
        const factor = e.deltaY < 0 ? 1.1 : 0.91;
        const next = Math.max(0.45, Math.min(2.2, scale * factor));
        const ratio = next / scale;
        panX = mx - (mx - panX) * ratio;
        panY = my - (my - panY) * ratio;
        scale = next;
      }} else {{
        panX -= e.deltaX;
        panY -= e.deltaY;
      }}
      applyTransform();
    }}
  }}, {{ passive: false }});

  stage.addEventListener('mousedown', function(e) {{
    if (e.target.closest('.drawer') || e.target.closest('.popover') || e.target.closest('.log-node') || e.target.closest('.hop-link')) return;
    isPanning = true;
    startX = e.clientX - panX;
    startY = e.clientY - panY;
    stage.classList.add('panning');
  }});
  window.addEventListener('mousemove', function(e) {{
    if (!isPanning) return;
    panX = e.clientX - startX;
    panY = e.clientY - startY;
    applyTransform();
  }});
  window.addEventListener('mouseup', function() {{
    isPanning = false;
    stage.classList.remove('panning');
  }});

  // 카테고리 칩 초기화
  function renderCatBar() {{
    document.getElementById('cat-bar').innerHTML = CATEGORIES.map(c =>
      `<button type="button" class="cat-chip ${{c === activeCategory ? 'active' : ''}}" onclick="window.__setCat('${{c}}')">${{c}}</button>`
    ).join('');
  }}

  window.__setCat = function(c) {{
    activeCategory = c;
    renderCatBar();
    renderInspector();
  }};

  window.__onFilterChange = function() {{ renderInspector(); }};

  window.__copyVal = function(val) {{
    navigator.clipboard?.writeText(String(val)).then(() => showToast('값 복사됨'));
  }};

  window.__copyCurrent = function() {{
    const item = LOGS[currentLogIdx];
    const hop = HOPS[currentHopIdx];
    let text = '';
    if (currentTab === 'diff' && hop) text = JSON.stringify(hop.diffs, null, 2);
    else if (currentTab === 'header' && item) text = JSON.stringify(item.header_700B, null, 2);
    else if (currentTab === 'raw' && item) text = item.raw_body;
    else if (item) text = JSON.stringify(item.parsed_body_json, null, 2);
    navigator.clipboard?.writeText(text).then(() => showToast('클립보드에 복사되었습니다'));
  }};

  function renderInspector() {{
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
    if (!item && !hop) return;

    const pillEl = document.getElementById('dr-pill');
    const titleEl = document.getElementById('dr-title');
    const metaEl = document.getElementById('dr-meta');
    const bodyEl = document.getElementById('dr-body');
    const controlsEl = document.getElementById('field-controls');
    const lblHideEmpty = document.getElementById('lbl-hide-empty');
    const lblDiffOnly = document.getElementById('lbl-diff-only');
    const query = (document.getElementById('field-search').value || '').trim().toLowerCase();
    const hideEmpty = document.getElementById('chk-hide-empty').checked;
    const diffOnly = document.getElementById('chk-diff-only').checked;

    // 탭 카운트 배지 갱신
    if (item) {{
      const fCnt = Object.keys(item.parsed_body_json).filter(k => !k.startsWith('_')).length;
      document.getElementById('tb-field-cnt').textContent = String(fCnt);
    }}
    const diffBadge = document.getElementById('tb-diff-cnt');
    if (hop) {{
      diffBadge.textContent = String(hop.diff_count);
      diffBadge.className = 'tab-badge' + (hop.diff_count > 0 ? ' warn' : '');
    }}

    const showControls = currentTab === 'fields' || currentTab === 'diff';
    controlsEl.classList.toggle('hidden', !showControls);
    lblHideEmpty.style.display = currentTab === 'fields' ? 'inline-flex' : 'none';
    lblDiffOnly.style.display = currentTab === 'diff' ? 'inline-flex' : 'none';

    if (currentTab === 'diff' && hop) {{
      const sLog = LOGS[hop.sender_idx];
      const rLog = LOGS[hop.receiver_idx];
      titleEl.textContent = hop.label;
      pillEl.textContent = hop.has_diff ? (`DIFF ${{hop.diff_count}}건`) : '100% 일치';
      pillEl.className = 'status-pill ' + (hop.has_error ? 'err' : (hop.has_diff ? 'err' : 'ok'));
      if (hop.has_diff && !hop.has_error) pillEl.style.background = '#d97706'; else pillEl.style.background = '';

      metaEl.innerHTML =
        `<span>송신 <b>${{sLog.header_700B.source_system}}(${{sLog.header_700B.step_code}} · ${{sLog.body_format}})</b></span>` +
        `<span>수신 <b>${{rLog.header_700B.source_system}}(${{rLog.header_700B.step_code}} · ${{rLog.body_format}})</b></span>` +
        `<span>비교 필드 <b>${{hop.diffs.length}}개</b></span>`;

      const filtered = hop.diffs.filter(d => {{
        const meta = FIELD_META[d.field] || {{ category: '기타', desc: '' }};
        if (diffOnly && d.status === 'SAME') return false;
        if (activeCategory !== '전체' && meta.category !== activeCategory) return false;
        if (query) {{
          const hay = (d.field + ' ' + meta.desc + ' ' + meta.category + ' ' + String(d.sender ?? '') + ' ' + String(d.receiver ?? '')).toLowerCase();
          if (!hay.includes(query)) return false;
        }}
        return true;
      }});
      document.getElementById('match-count').textContent = `${{filtered.length}}/${{hop.diffs.length}}`;

      if (!filtered.length) {{
        bodyEl.innerHTML = '<div class="empty-rows">조건에 맞는 필드가 없습니다. <b>"차이만 보기"</b>를 해제하거나 검색어를 지워보세요.</div>';
        return;
      }}
      const rows = filtered.map(d => {{
        const meta = FIELD_META[d.field] || {{ category: '기타', desc: '' }};
        const sv = d.sender === null || d.sender === undefined || d.sender === '' ? '<span class="f-val empty">(없음)</span>' : esc(d.sender);
        const rv = d.receiver === null || d.receiver === undefined || d.receiver === '' ? '<span class="f-val empty">(없음)</span>' : esc(d.receiver);
        return `<tr class="diff-row-${{d.status}}">` +
          `<td><span class="f-name">${{esc(d.field)}}</span><span class="f-desc">${{esc(meta.desc)}} · ${{esc(meta.category)}}</span></td>` +
          `<td class="f-val">${{sv}}</td>` +
          `<td class="f-val">${{rv}}</td>` +
          `<td><span class="diff-badge ${{d.status}}">${{esc(d.status === 'DROPPED_AT_RECEIVER' ? '수신누락' : d.status === 'CHANGED' ? '값변경' : d.status === 'ADDED_AT_RECEIVER' ? '수신추가' : '일치')}}</span></td>` +
          `</tr>`;
      }}).join('');
      bodyEl.innerHTML = `<table class="kv-table"><thead><tr><th>필드 / 설명</th><th>송신 ${{sLog.header_700B.source_system}}(${{sLog.header_700B.step_code}})</th><th>수신 ${{rLog.header_700B.source_system}}(${{rLog.header_700B.step_code}})</th><th>판정</th></tr></thead><tbody>${{rows}}</tbody></table>`;
      return;
    }}

    if (!item) return;
    const h = item.header_700B;
    pillEl.style.background = '';
    pillEl.textContent = item.role;
    pillEl.className = 'status-pill ' + (item.isError ? 'err' : 'ok');
    titleEl.textContent = `${{h.source_system}} · ${{h.step_code}} ${{h.step_label}}${{h.call_seq ? ' #' + h.call_seq : ''}}`;

    metaEl.innerHTML =
      `<span>구간 <b>${{h.from_system}} → ${{h.to_system}}</b></span>` +
      `<span>포맷 <b>${{item.body_format}}</b></span>` +
      `<span>소요 <b>${{h.elapsed_ms}}ms</b></span>` +
      `<span>에러 <b style="color:${{h.error_code ? '#f87171' : '#34d399'}}">${{h.error_code || 'OK'}}</b></span>`;

    if (currentTab === 'fields') {{
      const entries = Object.entries(item.parsed_body_json).filter(([k]) => !k.startsWith('_'));
      const filtered = entries.filter(([k, v]) => {{
        const meta = FIELD_META[k] || {{ category: '기타', desc: '' }};
        const isEmpty = v === '' || v === null || v === undefined;
        if (hideEmpty && isEmpty) return false;
        if (activeCategory !== '전체' && meta.category !== activeCategory) return false;
        if (query) {{
          const hay = (k + ' ' + meta.desc + ' ' + meta.category + ' ' + String(v ?? '')).toLowerCase();
          if (!hay.includes(query)) return false;
        }}
        return true;
      }});
      document.getElementById('match-count').textContent = `${{filtered.length}}/${{entries.length}}`;
      if (!filtered.length) {{
        bodyEl.innerHTML = '<div class="empty-rows">일치하는 전문 필드가 없습니다.</div>';
        return;
      }}
      const rows = filtered.map(([k, v]) => {{
        const meta = FIELD_META[k] || {{ category: '기타', desc: '' }};
        const isEmpty = v === '' || v === null || v === undefined;
        const isErrVal = k === 'resultOrErrCode' && String(v).startsWith('ERR');
        const valHtml = isEmpty ? '(비어있음)' : esc(v);
        const safeCopy = String(v ?? '').replace(/\\\\/g, '\\\\\\\\').replace(/'/g, "\\\\'");
        return `<tr>` +
          `<td><span class="cat-tag">${{esc(meta.category)}}</span></td>` +
          `<td><span class="f-name">${{esc(k)}}</span><span class="f-desc">${{esc(meta.desc)}}</span></td>` +
          `<td class="f-val ${{isEmpty ? 'empty' : ''}} ${{isErrVal ? 'err-val' : ''}}" title="클릭하여 값 복사" onclick="window.__copyVal('${{safeCopy}}')">${{valHtml}}</td>` +
          `</tr>`;
      }}).join('');
      bodyEl.innerHTML = `<table class="kv-table"><thead><tr><th style="width:78px">분류</th><th style="width:44%">필드명 / 설명</th><th>값 (클릭 복사)</th></tr></thead><tbody>${{rows}}</tbody></table>`;
      return;
    }}

    if (currentTab === 'header') {{
      const rows = Object.entries(h).map(([k, v]) =>
        `<tr><td class="f-name">${{esc(k)}}</td><td class="f-val">${{v === null || v === '' ? '<span class="f-val empty">(없음)</span>' : esc(v)}}</td></tr>`
      ).join('');
      bodyEl.innerHTML = `<table class="kv-table"><thead><tr><th style="width:42%">표준 700B 헤더 항목</th><th>값</th></tr></thead><tbody>${{rows}}</tbody></table>`;
      return;
    }}

    if (currentTab === 'json') {{
      bodyEl.innerHTML = '<pre class="code-box">' + esc(JSON.stringify(item.parsed_body_json, null, 2)) + '</pre>';
      return;
    }}

    bodyEl.innerHTML = '<pre class="code-box">' + esc('/* ' + item.body_format + ' 원문 (' + item.raw_body.length + ' chars) */\\n' + item.raw_body) + '</pre>';
  }}

  window.__selectLog = function(idx) {{
    currentLogIdx = idx;
    if (LOGS[idx] && LOGS[idx].linkedHopIdx >= 0) currentHopIdx = LOGS[idx].linkedHopIdx;
    if (currentTab === 'diff') currentTab = 'fields';
    drawer.classList.add('open');
    window.__closePopovers();
    renderInspector();
  }};
  window.__selectHop = function(hopIdx) {{
    currentHopIdx = hopIdx;
    if (HOPS[hopIdx]) currentLogIdx = HOPS[hopIdx].sender_idx;
    currentTab = 'diff';
    document.getElementById('chk-diff-only').checked = HOPS[hopIdx] && HOPS[hopIdx].has_diff;
    drawer.classList.add('open');
    window.__closePopovers();
    renderInspector();
  }};
  window.__setTab = function(tab) {{
    currentTab = tab;
    renderInspector();
  }};
  window.__closeDrawer = function() {{
    drawer.classList.remove('open');
  }};
  window.__toggleWide = function() {{
    const isWide = drawer.classList.toggle('wide');
    document.getElementById('btn-wide').textContent = isWide ? '⇥ 기본폭' : '⤢ 넓게';
  }};
  window.__togglePopover = function(id) {{
    document.querySelectorAll('.popover').forEach(p => {{
      if (p.id === id) p.classList.toggle('open');
      else p.classList.remove('open');
    }});
  }};
  window.__closePopovers = function() {{
    document.querySelectorAll('.popover').forEach(p => p.classList.remove('open'));
  }};

  window.addEventListener('keydown', e => {{
    if (e.key === 'Escape') {{
      window.__closeDrawer();
      window.__closePopovers();
    }}
  }});
  window.addEventListener('resize', () => fitCanvas(true));

  renderCatBar();
  requestAnimationFrame(() => fitCanvas(true));
}})();
</script>
</body>
</html>
"""
