import { measureBoundary } from "./engine.js";
const metersPerUnit = new Map([["mm", 0.001], ["cm", 0.01], ["m", 1], ["in", 0.0254], ["ft", 0.3048]]);
const dwgUnits = new Map([["Millimeters", "mm"], ["Centimeters", "cm"], ["Meters", "m"], ["Inches", "in"], ["Feet", "ft"]]);
export const suggestedUnit = value => dwgUnits.get(value) || "";
export const quantityText = value => String(Number(value.toPrecision(12)));

export async function measure(entities, method, drawingUnit, scope, confirmed) {
  if (!entities.length) throw new Error("도면에서 근거 객체를 선택하세요.");
  if (method === "count") {
    return { method: "manual-count", quantity: entities.length, unit: "개",
      formula: "선택 객체 " + entities.length + "개 × 1", note: "선택한 객체 하나를 실제 부재 한 개로 계산합니다." };
  }
  const factor = metersPerUnit.get(drawingUnit);
  if (!factor || !confirmed) throw new Error("모형 공간의 도면 단위와 실제 측정면을 확인하세요.");
  if (method === "length") {
    const segments = entities.map(({ type, points, handle, lineElevationChange }) => {
      if (type !== "Line" || points.length !== 2 || lineElevationChange !== 0) {
        throw new Error("양 끝의 높이가 같은 모형 공간 직선(LINE)만 선택하세요.");
      }
      const [a, b] = points;
      const length = Math.hypot(a[0] - b[0], a[1] - b[1]);
      if (!Number.isFinite(length) || length <= 0) throw new Error("유효한 직선 길이를 확인할 수 없습니다.");
      return { handle, length };
    });
    const raw = segments.reduce((sum, segment) => sum + segment.length, 0);
    const quantity = raw * factor;
    if (!Number.isFinite(quantity) || quantity <= 0) throw new Error("변환한 길이가 계산 범위를 벗어났습니다.");
    return { method: "straight-length", quantity, unit: "m", drawingUnit, segments,
      formula: `직선 ${segments.length}개 합계 ${quantityText(raw)} ${drawingUnit} × ${factor} m/${drawingUnit} = ${quantityText(quantity)} m`,
      note: `확인한 도면 뷰는 ‘${scope}’입니다. 원본 모형 공간의 직선 끝점 간 거리를 합산했습니다.` };
  }
  if (method === "area") {
    const { area, duplicateEdges: duplicates, key, elevation, error } = await measureBoundary(entities);
    if (error) throw new Error(error);
    const quantity = area * factor ** 2;
    if (!Number.isFinite(quantity) || quantity <= 0) throw new Error("선택한 경계의 면적을 확인할 수 없습니다.");
    const multiplier = (factor ** 2).toFixed(12).replace(/\.?0+$/, "");
    return { method: "boundary-area", quantity, unit: "m²", boundaryKey: key, boundaryZ: elevation, drawingUnit,
      formula: `경계 면적 ${quantityText(area)} ${drawingUnit}² × ${multiplier} = ${quantityText(quantity)} m²`,
      note: `측정면 ‘${scope}’의 닫힌 경계 1개를 계산했습니다.` + (duplicates ? ` 겹친 선분 ${duplicates}개는 한 번만 집계했습니다.` : "") };
  }
  throw new Error("산출 방법을 선택하세요.");
}


