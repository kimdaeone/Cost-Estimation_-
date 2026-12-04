"""Present the exported estimate as working sheets and printable schedules."""
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.properties import PageSetupProperties


def format_estimate_pages(book, drawing_name):
    for sheet in book:
        sheet.sheet_view.showGridLines = False
        sheet.sheet_view.zoomScale = 90
        sheet.sheet_format.defaultRowHeight = 22
        sheet.print_title_rows = "1:1"
        sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.paperSize = sheet.PAPERSIZE_A3 if sheet.max_column > 12 else sheet.PAPERSIZE_A4
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
        sheet.page_margins.left = sheet.page_margins.right = 0.3
        sheet.oddHeader.center.text = sheet.title
        sheet.oddFooter.left.text = drawing_name[:120].replace("&", "&&")
        sheet.oddFooter.right.text = "&P / &N"
        for cell in sheet[1]:
            if cell.value == "행 ID":
                sheet.column_dimensions[cell.column_letter].hidden = True
        for row in sheet.iter_rows(min_row=2):
            is_subtotal = any(cell.value == "단가 입력 완료분 소계" for cell in row)
            for cell in row:
                cell.border = Border(bottom=Side(style="hair", color="CBD1D8"))
                if is_subtotal:
                    cell.fill = PatternFill("solid", fgColor="E9EDF7")
                    cell.font = Font(bold=True, color="223958")
                if cell.data_type == "n" and cell.value is not None:
                    cell.alignment = Alignment(horizontal="right", vertical="top")
                    cell.number_format = "#,##0" if cell.value == int(cell.value) else "#,##0.############"
