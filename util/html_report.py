from config.result import Result
from datetime import datetime
from config.settings import PLATFORM_NAME, BUILD_VERSION


def generate_html_report(results, output_path="test_report.html", test_info=None):
    """
    生成可视化的 HTML 测试报告（工业蓝风格）。

    Args:
        results: [(case_id, module, status, msg, duration), ...]
        output_path: 输出文件路径
        test_info: 字典，可包含 project, product, sn, start_time, end_time 等信息
    """

    total = len(results)
    passed = sum(1 for _, _, status, _, _ in results if status == Result.PASS)
    failed = sum(1 for _, _, status, _, _ in results if status == Result.FAIL)
    errors = sum(1 for _, _, status, _, _ in results if status == Result.ERROR)
    skipped = sum(1 for _, _, status, _, _ in results if status == Result.SKIP)
    pass_rate = (passed / total * 100) if total > 0 else 0

    # 判断总体结果
    if failed > 0 or errors > 0:
        overall_result = "FAIL"
        result_color = "#e02f2f"
    else:
        overall_result = "PASS"
        result_color = "#1a9c53"

    # 品牌主标题：PLATFORM_NAME 拆分为品牌名 + 型号（型号部分青色高亮）
    name_parts = PLATFORM_NAME.split("-", 1)
    if len(name_parts) == 2:
        brand_main = name_parts[0]
        brand_model = name_parts[1]
    else:
        brand_main = PLATFORM_NAME
        brand_model = "FCT"

    # 生成用例表格行
    case_rows = ""
    for case_id, module, status, msg, duration in results:
        if status == Result.PASS:
            row_class = "s-pass"
            status_color = "#2ee66e"
            status_icon = "PASS"
        elif status == Result.FAIL:
            row_class = "s-fail"
            status_color = "#ff5f57"
            status_icon = "FAIL"
        elif status == Result.ERROR:
            row_class = "s-err"
            status_color = "#ffb648"
            status_icon = "ERROR"
        elif status == Result.SKIP:
            row_class = "s-skip"
            status_color = "#9aa3b2"
            status_icon = "SKIP"
        else:
            row_class = "s-unk"
            status_color = "#888888"
            status_icon = "?"

        msg_display = msg if msg and msg != "NA" else "-"
        duration_display = f"{duration:.2f}s" if duration is not None else "-"

        case_rows += f"""
        <tr class="{row_class}">
            <td>{case_id}</td>
            <td>{module}</td>
            <td class="st" style="color:{status_color};">[{status_icon}]</td>
            <td class="cost">{duration_display}</td>
            <td>{msg_display}</td>
        </tr>"""

    # 测试信息
    info_html = ""
    if test_info:
        info_html = '<div class="info">'
        if test_info.get('project'):
            info_html += f'<div class="info-item"><b>项目 PROJECT</b><br>{test_info["project"]}</div>'
        if test_info.get('product'):
            info_html += f'<div class="info-item"><b>产品 PRODUCT</b><br>{test_info["product"]}</div>'
        if test_info.get('sn'):
            info_html += f'<div class="info-item"><b>序列号 S/N</b><br>{test_info["sn"]}</div>'
        if test_info.get('start_time'):
            info_html += f'<div class="info-item"><b>开始时间 START</b><br>{test_info["start_time"]}</div>'
        if test_info.get('end_time'):
            info_html += f'<div class="info-item"><b>结束时间 END</b><br>{test_info["end_time"]}</div>'
        if test_info.get('total_time'):
            info_html += f'<div class="info-item"><b>总耗时 ELAPSED</b><br>{test_info["total_time"]:.2f}s</div>'
        info_html += '</div>'

    html = f"""<!DOCTYPE html>
<html lang="zh">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{PLATFORM_NAME} 测试报告 - {overall_result}</title>
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{
            font-family: 'Consolas', 'Microsoft YaHei', 'Segoe UI', monospace;
            background: #0d1b2a;
            color: #d8e2ec;
            padding: 24px;
        }}
        .wrap {{
            max-width: 1280px;
            margin: 0 auto;
            border: 1px solid #1e3a5f;
            background: #10233a;
        }}
        /* ---------- 头部：品牌主标题区 ---------- */
        .head {{
            background: #0a1626;
            border-bottom: 2px solid #1e6fff;
            padding: 18px 26px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 10px;
            position: relative;
        }}
        .brand {{
            display: flex;
            align-items: baseline;
            gap: 10px;
        }}
        .brand .main {{
            font-family: 'Arial Black', 'Segoe UI', 'Microsoft YaHei', sans-serif;
            font-size: 2.1rem;
            font-weight: 900;
            letter-spacing: 6px;
            color: #ffffff;
            text-transform: uppercase;
            line-height: 1;
            text-shadow: 0 2px 0 #00000055, 0 0 24px #1e6fff33;
        }}
        .brand .model {{
            font-family: 'Arial Black', 'Segoe UI', sans-serif;
            font-size: 2.1rem;
            font-weight: 900;
            letter-spacing: 6px;
            color: #1e6fff;
            text-transform: uppercase;
            line-height: 1;
            text-shadow: 0 2px 0 #00000055, 0 0 26px #1e6fff88;
        }}
        .brand .sub {{
            font-size: .72rem;
            color: #54739c;
            letter-spacing: 3px;
            border: 1px solid #1e3a5f;
            padding: 4px 10px;
            background: #0d1e33;
        }}
        .meta {{
            font-size: .8rem;
            color: #7d9bc4;
            text-align: right;
            line-height: 1.7;
        }}
        /* ---------- 总体结论区 ---------- */
        .over {{
            padding: 20px 26px 8px;
            border-left: 8px solid #e02f2f;
            background: #0d1e33;
        }}
        .over.pass {{ border-left-color: #1a9c53; }}
        .over .big {{
            font-size: 3rem;
            font-weight: 900;
            color: #e02f2f;
            letter-spacing: 8px;
            font-family: 'Arial Black', 'Consolas', sans-serif;
        }}
        .over.pass .big {{ color: #1a9c53; }}
        .over .desc {{
            color: #7d9bc4;
            font-size: .86rem;
            margin-top: 8px;
            letter-spacing: 1px;
        }}
        .over .desc b {{ color: #8fc0ff; }}
        /* ---------- 统计面板 ---------- */
        .secbar {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
            gap: 1px;
            background: #1e3a5f;
            margin: 16px 26px;
            border: 1px solid #1e3a5f;
        }}
        .sec {{
            background: #0d1e33;
            padding: 16px 8px;
            text-align: center;
            border-left: 4px solid transparent;
        }}
        .sec .n {{ font-size: 2rem; font-weight: 800; color: #8fc0ff; }}
        .sec .l {{ font-size: .72rem; color: #7d9bc4; letter-spacing: 2px; margin-top: 4px; }}
        .sec.total {{ border-left-color: #1e6fff; }} .sec.total .n {{ color: #1e6fff; }}
        .sec.pass {{ border-left-color: #1a9c53; }} .sec.pass .n {{ color: #2ee66e; }}
        .sec.fail {{ border-left-color: #e02f2f; }} .sec.fail .n {{ color: #ff5f57; }}
        .sec.err {{ border-left-color: #ef8a00; }} .sec.err .n {{ color: #ffb648; }}
        .sec.skip {{ border-left-color: #9aa3b2; }} .sec.skip .n {{ color: #9aa3b2; }}
        .sec.rate {{ border-left-color: #e02f2f; }} .sec.rate .n {{ color: #ff5f57; }}
        /* ---------- 测试信息 ---------- */
        .info {{
            margin: 0 26px 16px;
            border: 1px solid #1e3a5f;
            background: #0d1e33;
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
        }}
        .info-item {{
            padding: 10px 14px;
            border-right: 1px solid #1e3a5f;
            font-size: .88rem;
            line-height: 1.6;
        }}
        .info-item b {{
            color: #1e6fff;
            font-size: .7rem;
            letter-spacing: 2px;
        }}
        /* ---------- 进度条 ---------- */
        .band {{
            margin: 0 26px;
            height: 14px;
            border: 1px solid #1e3a5f;
            background: #0a1626;
            padding: 2px;
        }}
        .fill {{
            height: 100%;
            background: linear-gradient(90deg, #1a9c53 0%, #1a9c53 var(--pass, 50%), #e02f2f var(--pass, 50%), #e02f2f 100%);
        }}
        /* ---------- 用例表格 ---------- */
        .th {{
            background: #1e6fff;
            color: #ffffff;
            padding: 12px 26px;
            font-weight: 700;
            letter-spacing: 4px;
            margin: 22px 0 0;
            font-family: 'Arial Black', 'Segoe UI', sans-serif;
            font-size: .95rem;
        }}
        table {{ width: 100%; border-collapse: collapse; font-size: .86rem; }}
        th {{
            background: #1e3a5f;
            color: #8fc0ff;
            text-align: left;
            padding: 9px 14px;
            border-bottom: 2px solid #1e6fff;
            letter-spacing: 1px;
        }}
        td {{
            padding: 8px 14px;
            border-bottom: 1px solid #1a3152;
            vertical-align: top;
            word-break: break-word;
        }}
        td.st {{ font-weight: 700; white-space: nowrap; }}
        td.cost {{ color: #7d9bc4; white-space: nowrap; }}
        tbody tr.s-pass {{ background: #0e2a1f; }}
        tbody tr.s-fail {{ background: #2a1418; }}
        tbody tr.s-err {{ background: #2a2010; }}
        tbody tr.s-skip {{ background: #1b2230; color: #9aa3b2; }}
        tbody tr:hover {{ outline: 1px solid #1e6fff; background: #16304fa8; }}
        .ft {{
            background: #0a1626;
            border-top: 1px solid #1e3a5f;
            text-align: center;
            color: #54739c;
            font-size: .78rem;
            padding: 14px;
            letter-spacing: 1px;
        }}
        @media print {{
            body {{ background: #fff; }}
            .wrap {{ border: 1px solid #999; }}
            tr.s-pass {{ background: #eafff2 !important; }}
            tr.s-fail {{ background: #ffeaea !important; }}
        }}
    </style>
</head>
<body>
    <div class="wrap">
        <div class="head">
            <div class="brand">
                <span class="main">{brand_main}</span><span class="model">{brand_model}</span>
                <span class="sub">OFFICIAL TEST REPORT</span>
            </div>
            <div class="meta">
                版本: {BUILD_VERSION}<br>
                生成时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
            </div>
        </div>

        <div class="over {'pass' if overall_result == 'PASS' else 'fail'}">
            <div class="big">{overall_result}</div>
            <div class="desc">
                PASS <b>{passed}</b> ｜ FAIL <b>{failed}</b> ｜ ERROR <b>{errors}</b> ｜ SKIP <b>{skipped}</b> ｜
                TOTAL <b>{total}</b> ｜ 通过率 <b>{pass_rate:.1f}%</b>
            </div>
        </div>

        <div class="secbar">
            <div class="sec total"><div class="n">{total}</div><div class="l">TOTAL</div></div>
            <div class="sec pass"><div class="n">{passed}</div><div class="l">PASS</div></div>
            <div class="sec fail"><div class="n">{failed}</div><div class="l">FAIL</div></div>
            <div class="sec err"><div class="n">{errors}</div><div class="l">ERROR</div></div>
            <div class="sec skip"><div class="n">{skipped}</div><div class="l">SKIP</div></div>
            <div class="sec rate"><div class="n">{pass_rate:.1f}%</div><div class="l">RATE</div></div>
        </div>

        {info_html}

        <div class="band"><div class="fill" style="--pass:{pass_rate:.1f}%"></div></div>

        <div class="th">CASE DETAILS</div>
        <table>
            <thead>
                <tr>
                    <th>ID</th>
                    <th>MODULE</th>
                    <th>STATUS</th>
                    <th>COST</th>
                    <th>MESSAGE</th>
                </tr>
            </thead>
            <tbody>
                {case_rows}
            </tbody>
        </table>

        <div class="ft">
            {PLATFORM_NAME} &copy; {datetime.now().year} ｜ Ramaxel Test Development Team
        </div>
    </div>
</body>
</html>"""

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html)

    return output_path