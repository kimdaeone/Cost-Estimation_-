"""Snapshot of detected items and evidence, including unmeasured and unapproved items."""
from io import BytesIO
import re
from statistics import median

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


from quantity_reference import compare as reference_comparison


def drawing_index(project):
    """Read sheet numbers and titles in horizontal framed index tables."""
    bounds = {tuple(s["bounds"]) for s in project.get("scopes", []) if s["kind"] == "index" and s.get("bounds")}
    cells = [(g["text"].strip(), *g["points"][0][:2], g["handle"]) for g in project.get("geometry", [])
             if g.get("type") in ("TextEntity","MText") and g.get("visible",True) and g.get("points") and g.get("text")]
    found = {}
    for x0,y0,x1,y1 in bounds:
        table = [c for c in cells if x0<=c[1]<=x1 and y0<=c[2]<=y1]
        columns = sorted((c for c in table if "".join(c[0].split())=="도면번호"),key=lambda c:c[1])
        for i, header in enumerate(columns):
            left = header[1]
            right = columns[i+1][1] if i+1<len(columns) else x1
            name = [c for c in table if "".join(c[0].split())=="도면명" and left<c[1]<right]
            if len(name)!=1:
                continue
            width = name[0][1]-left
            numbers = sorted((c for c in table if abs(c[1]-left)<width*.25 and c[2]<header[2]
                              and re.fullmatch(r"[A-Za-z]+\s*-\s*\d+",c[0])),key=lambda c:-c[2])
            gaps = [a[2]-b[2] for a,b in zip(numbers,numbers[1:]) if a[2]>b[2]]
            if not gaps:
                continue
            for text,x,y,h in numbers:
                number = "".join(text.split())
                titles = [c for c in table if left+width*.35<c[1]<left+width*1.5 and abs(c[2]-y)<.3*median(gaps)]
                title = titles[0][0] if len(titles)==1 else "도면명 대조 필요"
                found[(number,h)] = (number,title,h,titles[0][3] if len(titles)==1 else None)
    return sorted(found.values())


def referenced_sheets(project, index):
    """Match index titles to title blocks, then assign each quantity by its scope anchor."""
    frames = {tuple(s["bounds"]) for s in project.get("scopes", []) if s.get("bounds")}
    scopes = {s["id"]:s for s in project.get("scopes", [])}
    points = {g["handle"]:g["points"][0] for g in project["geometry"] if g.get("points")}
    def key(title):
        return re.sub(r"[\W_]+","",title).casefold()
    cells = [(g["text"], *g["points"][0][:2]) for g in project["geometry"]
             if g.get("visible",True) and g.get("text") and g.get("points")]
    locations = {}
    for frame in frames:
        x0,y0,x1,y1 = frame
        footer = {key(t) for t,x,y in cells if x0<=x<=x1 and y0<=y<=y0+.16*(y1-y0)}
        matches = [num for num,title,_,_ in index if key(title) in footer
                   and (str(int(num.split("-")[-1])) in footer or key(num) in footer)]
        if len(matches)==1:
            locations[frame] = matches[0]
    linked = {}
    for row in project["rows"]:
        scope = scopes.get(row.get("scopeId"))
        if scope and scope.get("bounds"):
            num = locations.get(tuple(scope["bounds"]))
        else:
            source = [points[h] for h in row.get("handles",[]) if h in points]
            matches = {num for (x0,y0,x1,y1),num in locations.items()
                       if source and all(x0<=x<=x1 and y0<=y<=y1 for x,y,*_ in source)}
            num = next(iter(matches)) if len(matches)==1 else None
        if num:
            linked.setdefault(num,[]).append(row["item"])
    return linked


def review_workbook(project):
    book = Workbook()
    book.remove(book.active)

    def sheet(name, headers, widths):
        page = book.create_sheet(name)
        page.append(headers)
        page.freeze_panes = "B2"
        for index, width in enumerate(widths, 1):
            page.column_dimensions[get_column_letter(index)].width = width
        for cell in page[1]:
            cell.fill = PatternFill("solid", fgColor="173754")
            cell.font = Font(color="FFFFFF", bold=True)
        return page

    def append(page, values):
        page.append(values)
        for cell in page[page.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    overview = sheet("검토 범위", ["항목", "내용"], [22, 100])
    inventory = project.get("scheduleInventory", [])
    rows = project.get("rows", [])
    append(overview, ["원본 도면", project["name"]])
    append(overview, ["원본 SHA-256", project["source"].get("sha256")])
    append(overview, ["검토 대상", "이 파일에서 탐지한 표·산출 행·보류 항목입니다. 빈 수량은 미산출입니다. 도면 목록과 대조해 미탐지 공종을 확인하세요."])
    append(overview, ["부재표 규격 행", len(inventory)])
    append(overview, ["검토 수량 행", len(rows)])
    append(overview, ["승인 수량 행", sum(r["status"] == "approved" for r in rows)])
    index = drawing_index(project)
    append(overview, ["목록에서 찾은 도면 번호", len(index)])
    for message in project.get("warnings", []):
        append(overview, ["판독 주의", message])

    schedules = sheet("부재표", ["기호", "재질", "형태", "규격", "규격 상태", "표 출현 횟수", "연결 산출 행 ID", "표 셀 객체 번호", "물량 검토"], [16, 16, 16, 36, 16, 18, 36, 75, 50])
    statuses = {"complete": "판독", "incomplete": "미완성", "conflict": "규격 충돌"}
    for item in inventory:
        occurrences = item.get("occurrences", [])
        refs = [" / ".join(str(h or "미확인") for h in o["handles"]) for o in occurrences]
        linked = [r["id"] for r in rows if r.get("memberCode") == item["item"] and r.get("quantity") is not None]
        if linked and item.get("status") == "conflict":
            needed = "기호별 배치만 연결 · 설치 규격별 배분은 보류"
        elif linked:
            needed = "산출 행에서 측정 범위·산식·승인 상태 확인"
        elif item.get("status") == "conflict":
            needed = "미산출 · 적용할 규격 및 도면 범위 확인"
        else:
            needed = "미산출 · 설치 위치·측정 근거 확인"
        append(schedules, [item["item"], item.get("material"), item.get("shape"), item.get("spec"),
                           statuses.get(item.get("status"), item.get("status")), len(occurrences),
                           "\n".join(linked), "\n".join(refs), needed])

    quantities = sheet("산출 행", ["검토 상태", "범위", "품목", "규격", "수량", "단위", "산식", "근거 객체", "참고", "행 ID",
                                  "원본 수량", "수량 변경 사유"],
                       [16, 36, 26, 36, 15, 12, 54, 65, 80, 32, 15, 40])
    for row in rows:
        state = {"approved":"승인", "proposed":"제안", "rejected":"반려"}.get(row["status"],row["status"])
        append(quantities, [state,row.get("scope"),row["item"],row.get("spec"),row.get("quantity"),row.get("unit"),
                            row.get("formula"),", ".join(row.get("handles",[])),row.get("note"),row["id"],
                            row.get("originalQuantity"), row.get("quantityOverrideReason")])

    compare = sheet("실측 대조", ["품목", "적용 범위", "산출 수량", "산출 단위", "실측 수량 입력", "실측 단위 입력",
                               "차이 (실측−산출)", "측정면·제외 범위·근거 메모", "행 ID"], [27,38,17,17,20,20,25,70,36])
    for row in rows:
        append(compare,[row["item"],row.get("scope"),row.get("quantity"),row.get("unit"),None,None,None,None,row["id"]])
        i = compare.max_row
        compare[f"G{i}"] = (f'=IF(OR(C{i}="",E{i}="",F{i}=""),"",'
                            f'IF(D{i}=F{i},E{i}-C{i},"단위 확인"))')
        for col in ("E","F","H"):
            compare[f"{col}{i}"].fill = PatternFill("solid",fgColor="EAF4ED")

    pending = sheet("추가 근거", ["품목", "필요한 근거", "범위", "근거 객체"], [24, 86, 38, 70])
    titles = {s["id"]:s["title"] for s in project.get("scopes", [])}
    for item in project.get("pendingItems", []):
        scope = item.get("scope")
        append(pending, [item["item"], item.get("reason"), titles.get(scope,scope), ", ".join(item.get("handles", []))])

    linked = referenced_sheets(project, index)
    checklist = sheet("도면 목록 대조", ["도면 번호", "목록에 적힌 이름", "번호 객체", "이름 객체", "해당 도곽에 연결한 산출 행", "해당 공종 누락·중복 검토 메모"], [18, 60, 20, 20, 60, 80])
    for number,title,handle,title_handle in index:
        append(checklist, [number,title,handle,title_handle,"\n".join(linked.get(number, [])) or "자동 연결 미확인",None])
    scopes = sheet("도면 범위", ["발견한 도면명", "종류", "공사 시점", "제목 객체", "검토 메모"], [56, 16, 16, 18, 65])
    kinds = {"plan":"평면·배치", "detail":"상세", "section":"단면", "elevation":"입면", "index":"목록", "installation":"설치"}
    phases = {"before":"공사 전","after":"공사 후","both":"공사 전·후","unknown":"미확인"}
    for scope in project.get("scopes", []):
        append(scopes, [scope["title"], kinds.get(scope.get("kind"),scope.get("kind")),
                        phases.get(scope.get("phase"),scope.get("phase")), scope.get("handle"), None])
    reference = project.get("reference")
    if reference:
        reconciliation = sheet("외부 산출서 대조", ["원본 파일", "시트", "수량 셀", "위치", "품목", "규격", "기준 수량", "원본 단위", "단위 셀",
                              "도면 수량", "도면 단위", "차이 (도면−기준)", "대조 결과", "도면 행 ID", "도면 행 검토 상태", "원본 SHA-256"],
                               [32,20,12,26,28,24,16,12,12,16,12,20,24,42,20,72])
        indexed = {r["id"]:r for r in rows}
        for entry in reference_comparison(reference, rows):
            drawing = indexed.get(entry["drawingRowId"], {})
            state = {"approved":"승인","proposed":"제안","rejected":"반려"}.get(drawing.get("status"))
            append(reconciliation,[reference["name"], reference["sheet"], entry["cell"],entry["scope"],entry["item"],entry["spec"],
                entry["quantity"],entry["unit"],entry["unitCell"],entry["drawingQuantity"],drawing.get("unit"),
                entry["difference"],entry["result"],entry["drawingRowId"],state,reference["sha256"]])
    for page in book.worksheets[1:]:
        page.auto_filter.ref = page.dimensions
    data = BytesIO()
    book.save(data)
    return data.getvalue()
