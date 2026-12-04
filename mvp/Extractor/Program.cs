using ACadSharp;
using ACadSharp.IO;
using ACadSharp.Entities;
using ACadSharp.Tables;
using System.Security.Cryptography;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

if (args is ["--probe"])
{
    Console.WriteLine($"{typeof(DwgReader).Assembly.GetName().Name} {typeof(NetTopologySuite.Geometries.Geometry).Assembly.GetName().Name}");
    return;
}
if (args is ["boundary-area"])
{
    BoundaryArea.Run();
    return;
}
if (args.Length != 2) throw new ArgumentException("Usage: Extractor input.dwg output.json");
if (!Path.GetExtension(args[0]).Equals(".dwg", StringComparison.OrdinalIgnoreCase) || !Path.GetExtension(args[1]).Equals(".json", StringComparison.OrdinalIgnoreCase)) throw new ArgumentException("Expected input.dwg and output.json");
Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
using var input = File.OpenRead(args[0]);
var digest = Convert.ToHexString(SHA256.HashData(input));
input.Position = 0;
var notifications = new List<object>();
using var reader = new DwgReader(input);
reader.Configuration.KeepUnknownEntities = true;
reader.Configuration.KeepUnknownNonGraphicalObjects = true;
reader.OnNotification += (_, e) => notifications.Add(new { type = e.NotificationType.ToString(), message = e.Message });
var doc = reader.Read();
var entities = doc.Entities.Select(Extract).ToList();
var active = entities.Where(e => e.Visible && e.Points.Length != 0 && e.Text is not null).ToList();
var titlesByHandle = active.ToDictionary(e => e.Handle);
var inserts = InsertIndex.Build(doc);
var (scopes, pendingItems) = DrawingScopes.Build(entities, doc, inserts, Extract);
var rows = new List<object>();
var warnings = new List<string>();
var explicitCount = new Regex(@"^(?<item>[가-힣A-Za-z0-9 ·-]{1,40}?\s+철거)\s*\(\s*(?<n>[1-9][0-9]{0,4})\s*개소\s*\)$");
var matches = active.Select(e => (entity: e, match: explicitCount.Match(e.Text!))).Where(v => v.match.Success);
foreach (var group in matches.GroupBy(v => v.match.Groups["item"].Value.Trim()))
{
    if (group.Count() != 1)
    {
        warnings.Add($"{group.Key} 수량 주기가 여러 위치에 있습니다. 범위를 확인하십시오.");
        continue;
    }
    var (note, match) = group.Single();
    var quantity = int.Parse(match.Groups["n"].Value);
    var view = DrawingScopes.FindEnclosingView(note, scopes, titlesByHandle);
    var scope = view?.Title ?? "모형 공간 · 적용 범위 확인 필요";
    string[] handles = view is null ? [note.Handle] : [note.Handle, view.Handle];
    var review = view is null ? "주기의 적용 범위를 확인하십시오." : "같은 도곽 안의 가까운 제목입니다. 주기의 적용 범위를 확인하십시오.";
    if (view is null) warnings.Add($"{group.Key} 수량 주기의 도곽과 도면 제목을 확인하십시오.");
    rows.Add(new {
        id = "note-" + note.Handle, item = group.Key, spec = "도면 표기 개소", scope, scopeId = view?.Id, quantity, unit = "개소",
        formula = $"{quantity}개소 (원문 수량)", handles,
        note = $"원문 «{note.Text}». 위치 수량입니다. {review}"
    });
}
var unsupported = entities.Where(x => x.Points.Length == 0).GroupBy(x => x.Type).ToDictionary(g => g.Key, g => g.Count());
var externalReferences = doc.BlockRecords.Where(b => !string.IsNullOrWhiteSpace(b.BlockEntity.XRefPath))
    .Select(b => new { b.Name, path = b.BlockEntity.XRefPath }).ToList();
if (externalReferences.Count > 0) warnings.Add($"외부참조 {externalReferences.Count}건의 내용은 포함하지 않았습니다.");
if (unsupported.Count > 0) warnings.Add($"미리보기에서 생략한 객체 {unsupported.Values.Sum():N0}개가 있습니다. 객체 목록에서 유형을 확인하십시오.");
if (notifications.Count > 0) warnings.Add($"DWG 판독 알림 {notifications.Count:N0}건이 있습니다. JSON에서 상세 내용을 확인하십시오.");
warnings.Add("미리보기는 모형 공간의 일부 선과 문자를 표시합니다. 블록은 삽입점으로 표시합니다.");
if (rows.Count == 0) warnings.Add("자동 추출 조건에 맞는 철거 개소 주기가 없습니다.");
foreach (var (reason,count) in inserts.Skipped) warnings.Add($"블록 전개 제외 {count}건 · {reason}");
var result = new {
    source = new { fileName = Path.GetFileName(args[0]), sha256 = digest, version = doc.Header.Version.ToString(), units = doc.Header.InsUnits.ToString(), modelEntityCount = entities.Count },
    entities, rows, warnings, unsupported, externalReferences, notifications, inserts, scopes, pendingItems
};
var options = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase, Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping, DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull };
var output = Path.GetFullPath(args[1]);
Directory.CreateDirectory(Path.GetDirectoryName(output)!);
var temp = output + "." + Guid.NewGuid().ToString("N") + ".tmp";
try
{
    using (var stream = File.Create(temp)) JsonSerializer.Serialize(stream, result, options);
    File.Move(temp, output, true);
}
finally { File.Delete(temp); }

static double[] XY(double x, double y) => [x,y];

static Record Extract(Entity e)
{
    double[][] points = [];
    double? lineElevationChange = null;
    double? boundaryElevation = null;
    string? text = null, block = null;
    double? measurement = null;
    switch (e)
    {
        case Line l:
            points = [XY(l.StartPoint.X, l.StartPoint.Y), XY(l.EndPoint.X, l.EndPoint.Y)];
            var dz = l.EndPoint.Z - l.StartPoint.Z;
            if (double.IsFinite(dz)) lineElevationChange = dz;
            if (dz == 0) boundaryElevation = l.StartPoint.Z;
            break;
        case Arc a when a.Normal.Z == 1:
            var sweep = (a.EndAngle - a.StartAngle + Math.Tau) % Math.Tau;
            points = CirclePoints(a, a.StartAngle, sweep); break;
        case Circle c when c is not Arc && c.Normal.Z == 1: points = CirclePoints(c, 0, Math.Tau); break;
        case LwPolyline p when p.Normal.Z == 1 && p.Vertices.All(v => v.Bulge == 0):
            var poly = p.Vertices.Select(v => XY(v.Location.X, v.Location.Y)).ToList();
            if (p.IsClosed && poly.Count > 0) { poly.Add(poly[0]); boundaryElevation = p.Elevation; }
            points = poly.ToArray(); break;
        case Hatch h when h.Normal.X == 0 && h.Normal.Y == 0 && h.Normal.Z == 1 && h.Paths.Count == 1:
            var edges = h.Paths.Single().Edges;
            if (edges.Count == 1 && edges.First() is Hatch.BoundaryPath.Polyline hp && hp.IsClosed && !hp.HasBulge)
            {
                var loop = hp.Vertices.Select(v => XY(v.X, v.Y)).ToList();
                if (loop.Count > 0 && !loop[0].SequenceEqual(loop[^1])) loop.Add(loop[0]);
                points = loop.ToArray();
            }
            else if (edges.Count >= 3 && edges.All(edge => edge is Hatch.BoundaryPath.Line))
            {
                var lines = edges.Cast<Hatch.BoundaryPath.Line>().ToArray();
                if (lines.Select((edge, i) => edge.End == lines[(i + 1) % lines.Length].Start).All(joined => joined))
                    points = lines.Select(edge => XY(edge.Start.X, edge.Start.Y))
                        .Append(XY(lines[0].Start.X, lines[0].Start.Y)).ToArray();
            }
            if (points.Length >= 4) boundaryElevation = h.Elevation;
            break;
        case MText m: points = [XY(m.InsertPoint.X, m.InsertPoint.Y)]; text = m.PlainText; break;
        case TextEntity t: points = [XY(t.InsertPoint.X, t.InsertPoint.Y)]; text = t.Value; break;
        case Insert i: points = [XY(i.InsertPoint.X,i.InsertPoint.Y)]; block = i.Block?.Name; break;
        case Dimension d: points = [XY(d.TextMiddlePoint.X, d.TextMiddlePoint.Y)]; text = d.Text; measurement = d.Measurement; break;
        case Leader l: points = l.Vertices.Select(v => XY(v.X,v.Y)).ToArray(); break;
        case Point p: points = [XY(p.Location.X,p.Location.Y)]; break;
    }
    if (points.Any(p => p.Any(v => !double.IsFinite(v)))) points = [];
    if (measurement.HasValue && !double.IsFinite(measurement.Value)) measurement = null;
    return new(e.Handle.ToString("X"),e.GetType().Name,e.Layer.Name,points,text,block,measurement,
        !e.IsInvisible && e.Layer.IsOn && !e.Layer.Flags.HasFlag(LayerFlags.Frozen), lineElevationChange,
        e switch { MText mt when double.IsFinite(mt.Height) => mt.Height,
                   TextEntity tx when double.IsFinite(tx.Height) => tx.Height, _ => null },
        boundaryElevation is double height && double.IsFinite(height) ? height : null);
}

static double[][] CirclePoints(Circle circle, double start, double sweep)
{
    int steps = Math.Max(2, (int)Math.Ceiling(sweep * 12));
    return Enumerable.Range(0, steps + 1).Select(i => {
        var angle = start + sweep * i / steps;
        return XY(circle.Center.X + circle.Radius * Math.Cos(angle), circle.Center.Y + circle.Radius * Math.Sin(angle));
    }).ToArray();
}
record Record(string Handle, string Type, string Layer, double[][] Points, string? Text, string? BlockName, double? Measurement, bool Visible, double? LineElevationChange, double? TextHeight, double? BoundaryElevation = null);
