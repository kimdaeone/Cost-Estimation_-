const encoder = new TextEncoder();
const xml = text => String(text).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, "\ufffd")
  .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
const spreadsheet = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
const relationships = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const packageTypes = "http://schemas.openxmlformats.org/package/2006";
const prolog = '<?xml version="1.0" encoding="UTF-8"?>';
const mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

const crcTable = Array.from({ length: 256 }, (_, entry) => {
  let value = entry;
  for (let bit = 0; bit < 8; bit++) value = (value >>> 1) ^ (value & 1 ? 0xedb88320 : 0);
  return value;
});

function zip(files) {
  const parts = [];
  const directory = [];
  let offset = 0, directoryLength = 0;
  for (const [filename, content] of Object.entries(files)) {
    const name = encoder.encode(filename);
    const data = encoder.encode(prolog + content);
    const crc = data.reduce((value, byte) => (value >>> 8) ^ crcTable[(value ^ byte) & 255], -1) ^ -1;
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(4, 20, true);
    local.setUint16(12, 33, true);
    local.setUint32(14, crc, true);
    local.setUint32(18, data.length, true);
    local.setUint32(22, data.length, true);
    local.setUint16(26, name.length, true);
    parts.push(local.buffer, name, data);

    const central = new DataView(new ArrayBuffer(46));
    central.setUint32(0, 0x02014b50, true);
    central.setUint16(4, 20, true);
    central.setUint16(6, 20, true);
    central.setUint16(14, 33, true);
    central.setUint32(16, crc, true);
    central.setUint32(20, data.length, true);
    central.setUint32(24, data.length, true);
    central.setUint16(28, name.length, true);
    central.setUint32(42, offset, true);
    directory.push(central.buffer, name);
    directoryLength += central.byteLength + name.length;
    offset += local.byteLength + name.length + data.length;
  }
  const end = new DataView(new ArrayBuffer(22));
  const count = directory.length / 2;
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, count, true);
  end.setUint16(10, count, true);
  end.setUint32(12, directoryLength, true);
  end.setUint32(16, offset, true);
  return new Blob([...parts, ...directory, end.buffer], { type: mime });
}

export function approvedWorkbook(project) {
  const headers = ["도면", "위치", "품목", "규격", "수량", "단위", "산식", "근거 객체", "검토 참고", "행 ID",
    "원본 수량", "수량 변경 사유", "공종", "승인 프로그램 버전"];
  const values = project.rows.filter(row => row.status === "approved").map(row => [
    project.drawing.source.fileName, row.scope, row.item, row.spec, row.quantity, row.unit, row.formula,
    row.handles.join(", "), row.note, row.id, row.originalQuantity, row.quantityOverrideReason, row.trade, row.lastApprovalVersion,
  ]);
  const sheetRows = [headers, ...values].map((row, index) => {
    const number = index + 1;
    const cells = row.map((value, column) => {
      const ref = String.fromCharCode(65 + column) + number;
      if (typeof value === "number") return `<c r="${ref}"><v>${value}</v></c>`;
      return `<c r="${ref}" t="inlineStr"><is><t xml:space="preserve">${xml(value ?? "")}</t></is></c>`;
    });
    return `<row r="${number}">${cells.join("")}</row>`;
  });
  return zip({
    "[Content_Types].xml": `<Types xmlns="${packageTypes}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>`,
    "_rels/.rels": `<Relationships xmlns="${packageTypes}/relationships"><Relationship Id="rId1" Type="${relationships}/officeDocument" Target="xl/workbook.xml"/></Relationships>`,
    "xl/workbook.xml": `<workbook xmlns="${spreadsheet}" xmlns:r="${relationships}"><sheets><sheet name="승인 물량" sheetId="1" r:id="rId1"/></sheets></workbook>`,
    "xl/_rels/workbook.xml.rels": `<Relationships xmlns="${packageTypes}/relationships"><Relationship Id="rId1" Type="${relationships}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>`,
    "xl/worksheets/sheet1.xml": `<worksheet xmlns="${spreadsheet}"><sheetViews><sheetView workbookViewId="0"><pane xSplit="4" ySplit="1" topLeftCell="E2" activePane="bottomRight" state="frozen"/></sheetView></sheetViews><cols><col min="1" max="4" width="30" customWidth="1"/><col min="5" max="6" width="13" customWidth="1"/><col min="7" max="9" width="36" customWidth="1"/><col min="10" max="10" width="18" hidden="1"/></cols><sheetData>${sheetRows.join("")}</sheetData><autoFilter ref="A1:N${sheetRows.length}"/></worksheet>`,
  });
}

