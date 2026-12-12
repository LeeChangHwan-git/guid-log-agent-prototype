"""인터랙티브 GUID 거래 시퀀스 & 에러분석 & JSON 인스펙터 독립형 HTML 렌더러.

특징:
- 외부 CDN 의존성 ZERO (오프라인 단일 HTML 파일로 브라우저에서 바로 열림)
- 다크 / 라이트 테마 토글
- 4개 서버(CHANNEL, EAI, CORE_A, CORE_B) 왕복 시퀀스 SVG (100/200/300/400 + ★ROOT 최초 에러 강조 + 전파 강조)
- 각 화살표 또는 서버별 100→200→300→400 칩 클릭 시 우측 JSON 인스펙터(파싱 JSON / 700B 헤더 / 원문 / 위키 힌트) 즉시 전환
"""

import html as html_lib
import json

from src.schemas import UnifiedLog


def build_sequence_svg(logs: list[UnifiedLog]) -> str:
    actors = ["CHANNEL", "EAI", "CORE_A", "CORE_B"]
    actor_sub = {
        "CHANNEL": "스마트뱅킹 · JSON",
        "EAI": "인터페이스계 · XML",
        "CORE_A": "업무서버 A · FLAT",
        "CORE_B": "계정계 원장 · FLAT",
    }
    col_x = {name: 110 + i * 200 for i, name in enumerate(actors)}
    row_h = 46
    top_y = 84
    svg_w = 820
    svg_h = top_y + max(len(logs), 1) * row_h + 36
    first_err_idx = next((i for i, l in enumerate(logs) if l["error_code"]), -1)

    parts = [
        f'<svg id="guid-seq-svg" viewBox="0 0 {svg_w} {svg_h}" width="100%" xmlns="http://www.w3.org/2000/svg">',
        "<defs>",
        '<marker id="arrow-req" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#3b82f6"/></marker>',
        '<marker id="arrow-res" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#10b981"/></marker>',
        '<marker id="arrow-err" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#ef4444"/></marker>',
        "</defs>",
    ]

    # 참여 서버 헤더 카드 + 수직 생명선
    for name in actors:
        x = col_x[name]
        parts.append(f'<rect class="actor-box" x="{x-76}" y="12" width="152" height="46" rx="10"/>')
        parts.append(f'<text class="actor-title" x="{x}" y="32" text-anchor="middle">{name}</text>')
        parts.append(f'<text class="actor-sub" x="{x}" y="48" text-anchor="middle">{actor_sub[name]}</text>')
        parts.append(f'<line class="lifeline" x1="{x}" y1="58" x2="{x}" y2="{svg_h-18}" stroke-dasharray="5 5"/>')

    # E2E 왕복 화살표 (100/200/300/400)
    for i, log in enumerate(logs):
        y = top_y + i * row_h + 22
        x1 = col_x[log["from_system"]]
        x2 = col_x[log["to_system"]]
        is_err = bool(log["error_code"])
        is_root = i == first_err_idx
        is_res = log["step_code"] in (300, 400)

        if is_err:
            stroke = "#ef4444"
            marker = "url(#arrow-err)"
            row_cls = "seq-step is-root" if is_root else "seq-step is-err"
        elif is_res:
            stroke = "#10b981"
            marker = "url(#arrow-res)"
            row_cls = "seq-step is-res"
        else:
            stroke = "#3b82f6"
            marker = "url(#arrow-req)"
            row_cls = "seq-step is-req"

        dash = ' stroke-dasharray="6 3"' if is_res else ""
        stroke_w = "3.2" if is_root else "2.2"
        mid_x = (x1 + x2) / 2

        badge = " ★ ROOT CAUSE" if is_root else (" [전파]" if is_err else "")
        elapsed = f" · {log['elapsed_ms']}ms" if log["elapsed_ms"] is not None else ""
        label = f"#{i+1} [{log['source_system']} {log['step_code']}] {log['msg_type']} ({log['body_format']}){elapsed}{badge}"

        parts.append(f'<g class="{row_cls}" data-idx="{i}" onclick="window.__selectGuidStep({i})">')
        parts.append(f'<rect class="step-bg" x="18" y="{y-22}" width="{svg_w-36}" height="{row_h-6}" rx="8"/>')
        parts.append(f'<circle cx="{x1}" cy="{y}" r="3.5" fill="{stroke}"/>')
        parts.append(f'<line x1="{x1}" y1="{y}" x2="{x2}" y2="{y}" stroke="{stroke}" stroke-width="{stroke_w}"{dash} marker-end="{marker}"/>')
        parts.append(f'<text class="step-label" x="{mid_x}" y="{y-7}" text-anchor="middle" fill="{stroke}">{html_lib.escape(label)}</text>')
        parts.append("</g>")

    parts.append("</svg>")
    return "".join(parts)


def build_system_summary_html(logs_by_system: dict[str, list[UnifiedLog]], normalized_logs: list[UnifiedLog]) -> str:
    # (source_system, seq_no, step_code) -> E2E 인덱스 매핑 (칩 클릭 시 해당 화살표 선택!)
    idx_map = {
        (l["source_system"], l["seq_no"], l["step_code"]): i
        for i, l in enumerate(normalized_logs)
    }
    cards = []
    for srv in ["CHANNEL", "EAI", "CORE_A", "CORE_B"]:
        items = logs_by_system.get(srv, [])
        if not items:
            continue
        chips = []
        for x in items:
            step_idx = idx_map.get((x["source_system"], x["seq_no"], x["step_code"]), 0)
            cls = "chip err" if x["error_code"] else ("chip res" if x["step_code"] in (300, 400) else "chip req")
            chips.append(
                f'<button type="button" class="{cls}" onclick="window.__selectGuidStep({step_idx})">'
                f'{x["step_code"]} {x["from_system"]}→{x["to_system"]}</button>'
            )
        cards.append(
            f'<div class="sys-card"><div class="sys-name">{srv} <span class="sys-fmt">{items[0]["body_format"]}</span></div>'
            f'<div class="chip-row">{"<span class=arrow-sep>→</span>".join(chips)}</div></div>'
        )
    return "".join(cards)


def build_standalone_report_html(
    *,
    guid: str,
    tx_key: str,
    guid_date: str,
    normalized_logs: list[UnifiedLog],
    flow_diagram_svg: str,
    system_summary_html: str,
    error_analysis: dict,
) -> str:
    first_err_idx = error_analysis.get("first_error_idx", -1)
    default_idx = first_err_idx if first_err_idx >= 0 else 0
    total_ms = max((l["elapsed_ms"] or 0 for l in normalized_logs), default=0)
    has_error = bool(error_analysis.get("found"))
    tx_code = normalized_logs[0]["tx_code"] if normalized_logs else "-"

    step_payloads = []
    for i, l in enumerate(normalized_logs):
        if i == first_err_idx:
            role = "최초 에러 발생 (ROOT CAUSE)"
        elif l["error_code"]:
            role = "에러 전파 구간"
        else:
            role = "정상 구간"
        step_payloads.append({
            "stepNo": i + 1,
            "role": role,
            "isError": bool(l["error_code"]),
            "isRoot": i == first_err_idx,
            "body_format": l["body_format"],
            "header_700B": {
                "guid": l["guid"],
                "tx_key": l["tx_key"],
                "seq_no": l["seq_no"],
                "step_code": l["step_code"],
                "step_label": l["step_label"],
                "source_system": l["source_system"],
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

    payload_json = json.dumps(step_payloads, ensure_ascii=False).replace("</", "<\\/")

    if has_error:
        wiki_html = ""
        for hit in error_analysis.get("wiki_hits", []):
            wiki_html += (
                f'<div class="wiki-item"><b>[{html_lib.escape(hit["id"])}] {html_lib.escape(hit["title"])}</b>'
                f'<p>{html_lib.escape(hit["summary"])}</p>'
                f'<div class="wiki-res">조치 가이드: {html_lib.escape(hit["resolution"])}</div></div>'
            )
        status_banner = f"""
        <section class="banner err-banner">
          <div class="banner-head">
            <span class="pill err">★ ROOT CAUSE 감지</span>
            <span class="banner-title">#{first_err_idx+1} 경로 {error_analysis['first_error_seq']:03d} · {error_analysis['error_server']} [{error_analysis['first_error_step']}] — {error_analysis['error_code']}</span>
            <button type="button" class="jump-btn" onclick="window.__selectGuidStep({first_err_idx})">최초 에러 구간 보기</button>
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
            <span class="banner-title">모든 서버 및 인터페이스 구간이 정상 완료되었습니다.</span>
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
    --svg-bg: #0f172a; --actor-bg: #1e293b; --actor-stroke: #38bdf8; --lifeline: #334155;
    --step-hover: rgba(56, 189, 248, 0.12); --step-err-bg: rgba(239, 68, 68, 0.08); --step-root-bg: rgba(239, 68, 68, 0.22);
    --code-bg: #090e1a;
  }}
  html[data-theme="light"] {{
    --bg: #f1f5f9; --surface: #ffffff; --surface2: #f8fafc; --border: #cbd5e1;
    --text: #0f172a; --muted: #475569; --accent: #0284c7;
    --svg-bg: #fafbfd; --actor-bg: #0f172a; --actor-stroke: #0f172a; --lifeline: #cbd5e1;
    --step-hover: rgba(2, 132, 199, 0.10); --step-err-bg: rgba(239, 68, 68, 0.07); --step-root-bg: rgba(239, 68, 68, 0.18);
    --code-bg: #0f172a;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans KR", sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; }}
  .wrap {{ max-width: 1440px; margin: 0 auto; padding: 20px 24px 36px; }}
  .topbar {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 16px; }}
  .title-box h1 {{ margin: 0; font-size: 20px; font-weight: 800; letter-spacing: -0.02em; }}
  .title-box .sub {{ font-size: 12.5px; color: var(--muted); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; margin-top: 2px; }}
  .controls {{ display: flex; gap: 8px; align-items: center; }}
  .btn {{ border: 1px solid var(--border); background: var(--surface); color: var(--text); padding: 7px 12px; border-radius: 8px; font-size: 12.5px; font-weight: 600; cursor: pointer; }}
  .btn:hover {{ border-color: var(--accent); }}
  .btn.active {{ background: var(--accent); color: #0b1120; border-color: var(--accent); }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px; margin-bottom: 14px; }}
  .kpi {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 11px 14px; }}
  .kpi .k {{ font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }}
  .kpi .v {{ font-size: 16px; font-weight: 700; margin-top: 2px; }}
  .kpi .v.err {{ color: #f87171; }} .kpi .v.ok {{ color: #34d399; }}
  .banner {{ border-radius: 12px; padding: 14px 16px; margin-bottom: 16px; border: 1px solid; }}
  .err-banner {{ background: rgba(239, 68, 68, 0.10); border-color: rgba(239, 68, 68, 0.45); }}
  .ok-banner {{ background: rgba(16, 185, 129, 0.10); border-color: rgba(16, 185, 129, 0.45); }}
  .banner-head {{ display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 6px; }}
  .pill {{ font-size: 11.5px; font-weight: 800; padding: 3px 9px; border-radius: 999px; color: #fff; }}
  .pill.err {{ background: #dc2626; }} .pill.ok {{ background: #059669; }}
  .banner-title {{ font-weight: 700; font-size: 14px; }}
  .banner-msg {{ font-size: 13px; margin-bottom: 4px; }}
  .banner-prop {{ font-size: 12.5px; color: var(--muted); }}
  .jump-btn {{ margin-left: auto; background: #dc2626; color: #fff; border: none; border-radius: 7px; padding: 5px 10px; font-size: 12px; font-weight: 600; cursor: pointer; }}
  .wiki-item {{ margin-top: 10px; padding: 10px 12px; border-radius: 8px; background: var(--surface); border: 1px solid var(--border); font-size: 12.5px; }}
  .wiki-item p {{ margin: 4px 0; color: var(--muted); }}
  .wiki-res {{ color: var(--accent); font-weight: 600; }}
  .main-grid {{ display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(340px, 1fr); gap: 16px; align-items: start; }}
  @media (max-width: 1020px) {{ .main-grid {{ grid-template-columns: 1fr; }} }}
  .panel {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 14px; }}
  .panel-title {{ font-size: 13.5px; font-weight: 700; margin: 0 0 10px 0; display: flex; justify-content: space-between; align-items: center; }}
  .panel-hint {{ font-size: 11.5px; font-weight: 500; color: var(--muted); }}
  #guid-seq-svg {{ background: var(--svg-bg); border: 1px solid var(--border); border-radius: 10px; display: block; }}
  .actor-box {{ fill: var(--actor-bg); stroke: var(--actor-stroke); stroke-width: 1.2; }}
  .actor-title {{ fill: #f8fafc; font-size: 13px; font-weight: 800; }}
  .actor-sub {{ fill: #94a3b8; font-size: 10px; }}
  .lifeline {{ stroke: var(--lifeline); stroke-width: 1.3; }}
  .seq-step {{ cursor: pointer; transition: opacity 0.15s; }}
  .seq-step .step-bg {{ fill: transparent; stroke: transparent; stroke-width: 1.5; }}
  .seq-step.is-err .step-bg {{ fill: var(--step-err-bg); }}
  .seq-step.is-root .step-bg {{ fill: var(--step-root-bg); }}
  .seq-step:hover .step-bg {{ fill: var(--step-hover); }}
  .seq-step.selected .step-bg {{ stroke: var(--accent); stroke-width: 2; fill: var(--step-hover); }}
  .seq-step.dimmed {{ opacity: 0.22; }}
  .step-label {{ font-size: 11px; font-weight: 700; }}
  .sys-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 10px; margin-top: 12px; }}
  .sys-card {{ background: var(--surface2); border: 1px solid var(--border); border-radius: 9px; padding: 10px 12px; }}
  .sys-name {{ font-size: 12.5px; font-weight: 800; margin-bottom: 6px; display: flex; justify-content: space-between; }}
  .sys-fmt {{ font-size: 10.5px; color: var(--muted); font-family: ui-monospace, monospace; }}
  .chip-row {{ display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }}
  .chip {{ border: none; border-radius: 6px; padding: 3px 7px; font-size: 11px; font-weight: 700; cursor: pointer; color: #fff; }}
  .chip.req {{ background: #2563eb; }} .chip.res {{ background: #059669; }} .chip.err {{ background: #dc2626; }}
  .arrow-sep {{ color: var(--muted); font-size: 11px; }}
  .inspector {{ position: sticky; top: 16px; }}
  .insp-head {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 10px; }}
  .insp-title {{ font-size: 13.5px; font-weight: 800; color: var(--accent); }}
  .tabs {{ display: flex; gap: 6px; margin-bottom: 10px; flex-wrap: wrap; }}
  .tab {{ border: 1px solid var(--border); background: var(--surface2); color: var(--text); padding: 5px 10px; border-radius: 7px; font-size: 12px; font-weight: 600; cursor: pointer; }}
  .tab.active {{ background: var(--accent); color: #0b1120; border-color: var(--accent); }}
  pre.code-box {{ margin: 0; padding: 14px; border-radius: 10px; background: var(--code-bg); color: #e2e8f0; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; line-height: 1.5; max-height: 520px; overflow: auto; white-space: pre-wrap; word-break: break-all; border: 1px solid var(--border); }}
  .insp-meta {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 6px; margin-bottom: 10px; font-size: 12px; }}
  .meta-item {{ background: var(--surface2); border: 1px solid var(--border); border-radius: 7px; padding: 6px 9px; }}
  .meta-item span {{ display: block; font-size: 10.5px; color: var(--muted); }}
</style>
</head>
<body>
<div class="wrap">
  <header class="topbar">
    <div class="title-box">
      <h1>GUID 거래 로그 추적 &amp; 에러 분석 리포트</h1>
      <div class="sub">GUID: {html_lib.escape(guid)} · tx_key(33): {html_lib.escape(tx_key)}</div>
    </div>
    <div class="controls">
      <button type="button" id="btn-filter-err" class="btn" onclick="window.__toggleErrorFilter()">에러 구간만 강조</button>
      <button type="button" class="btn" onclick="window.__toggleTheme()">다크 / 라이트 전환</button>
    </div>
  </header>

  <section class="kpis">
    <div class="kpi"><div class="k">거래 일자 (guid[6:14])</div><div class="v">{html_lib.escape(guid_date)}</div></div>
    <div class="kpi"><div class="k">거래 코드</div><div class="v">{html_lib.escape(tx_code)}</div></div>
    <div class="kpi"><div class="k">수집 스냅샷 수</div><div class="v">{len(normalized_logs)}건 (4개 MCP)</div></div>
    <div class="kpi"><div class="k">최대 구간 소요시간</div><div class="v">{total_ms} ms</div></div>
    <div class="kpi"><div class="k">거래 상태</div><div class="v {'err' if has_error else 'ok'}">{'장애 (' + str(error_analysis.get('error_code')) + ')' if has_error else '정상 완료'}</div></div>
  </section>

  {status_banner}

  <div class="main-grid">
    <div>
      <section class="panel">
        <div class="panel-title">
          <span>E2E 왕복 시퀀스 다이어그램 (100/200/300/400)</span>
          <span class="panel-hint">각 화살표를 클릭하면 우측 인스펙터에 JSON 전문이 표시됩니다</span>
        </div>
        {flow_diagram_svg}
      </section>

      <section class="panel" style="margin-top:14px;">
        <div class="panel-title">
          <span>서버별 송수신 단계 (100→200→300→400)</span>
          <span class="panel-hint">각 단계 칩 클릭 시 해당 화살표로 이동</span>
        </div>
        <div class="sys-grid">{system_summary_html}</div>
      </section>
    </div>

    <aside class="panel inspector">
      <div class="insp-head">
        <div id="insp-title" class="insp-title">구간 JSON 인스펙터</div>
        <span id="insp-badge" class="pill ok">정상</span>
      </div>
      <div id="insp-meta" class="insp-meta"></div>
      <div class="tabs">
        <button type="button" class="tab active" data-tab="parsed" onclick="window.__setTab('parsed')">파싱된 통일 JSON</button>
        <button type="button" class="tab" data-tab="header" onclick="window.__setTab('header')">700B 표준헤더</button>
        <button type="button" class="tab" data-tab="raw" onclick="window.__setTab('raw')">원문 스냅샷</button>
        <button type="button" class="tab" onclick="window.__copyInspector()">JSON 복사</button>
      </div>
      <pre id="insp-code" class="code-box"></pre>
    </aside>
  </div>
</div>

<script>
(function() {{
  const STEPS = {payload_json};
  let currentIdx = {default_idx};
  let currentTab = 'parsed';
  let errorOnly = false;

  function renderInspector() {{
    const item = STEPS[currentIdx];
    if (!item) return;
    document.querySelectorAll('#guid-seq-svg .seq-step').forEach((el, i) => {{
      el.classList.toggle('selected', i === currentIdx);
      el.classList.toggle('dimmed', errorOnly && !STEPS[i].isError);
    }});

    document.getElementById('insp-title').textContent =
      '#' + item.stepNo + ' ' + item.header_700B.source_system + ' · ' + item.header_700B.step_label;
    const badge = document.getElementById('insp-badge');
    badge.textContent = item.role;
    badge.className = 'pill ' + (item.isError ? 'err' : 'ok');

    const h = item.header_700B;
    document.getElementById('insp-meta').innerHTML =
      '<div class="meta-item"><span>화살표 방향</span><b>' + h.from_system + ' → ' + h.to_system + '</b></div>' +
      '<div class="meta-item"><span>원문 포맷 / 소요</span><b>' + item.body_format + ' · ' + h.elapsed_ms + 'ms</b></div>' +
      '<div class="meta-item"><span>경로번호 / 시각</span><b>' + String(h.seq_no).padStart(3, '0') + ' · ' + h.timestamp.slice(11) + '</b></div>' +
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
    document.getElementById('insp-code').textContent = content;
  }}

  window.__selectGuidStep = function(idx) {{
    currentIdx = idx;
    renderInspector();
  }};
  window.__setTab = function(tab) {{
    currentTab = tab;
    document.querySelectorAll('.tab[data-tab]').forEach(el => {{
      el.classList.toggle('active', el.dataset.tab === tab);
    }});
    renderInspector();
  }};
  window.__toggleErrorFilter = function() {{
    errorOnly = !errorOnly;
    document.getElementById('btn-filter-err').classList.toggle('active', errorOnly);
    renderInspector();
  }};
  window.__toggleTheme = function() {{
    const html = document.documentElement;
    html.setAttribute('data-theme', html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark');
  }};
  window.__copyInspector = function() {{
    const text = document.getElementById('insp-code').textContent;
    if (navigator.clipboard) navigator.clipboard.writeText(text);
  }};

  renderInspector();
}})();
</script>
</body>
</html>
"""
