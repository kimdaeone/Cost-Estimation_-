using System.Security.Cryptography;
using System.Text.Json;
using NetTopologySuite.Geometries;
using NetTopologySuite.Operation.Linemerge;

// Each request measures one horizontal, straight-edged model-space face.
// Equal segments can come from a hatch, a polyline, and separate LINE entities.
public static class BoundaryArea
{
    public static void Run()
    {
        Console.InputEncoding = System.Text.Encoding.UTF8;
        Console.OutputEncoding = new System.Text.UTF8Encoding(false);
        Console.WriteLine(MeasureJson(Console.In.ReadToEnd()));
    }

    public static string MeasureJson(string json)
    {
        var entities = JsonSerializer.Deserialize<Record[]>(json,
            new JsonSerializerOptions { PropertyNameCaseInsensitive = true })!;
        try { return JsonSerializer.Serialize(Measure(entities)); }
        catch (ArgumentException error) { return JsonSerializer.Serialize(new { error = error.Message }); }
    }

    static object Measure(Record[] entities)
    {
        if (entities.Length == 0 || entities[0].BoundaryElevation is not double elevation)
            throw new ArgumentException("경계의 높이를 확인하려면 원본 DWG를 다시 여세요.");
        var edges = new HashSet<(Coordinate, Coordinate)>();
        var total = 0;
        foreach (var entity in entities)
        {
            if (!entity.Visible || entity.BoundaryElevation != elevation)
                throw new ArgumentException("같은 높이에서 보이는 경계만 선택하세요.");
            if (entity.Type is not ("Line" or "Hatch" or "LwPolyline") || entity.Points.Length < 2)
                throw new ArgumentException("직선, 닫힌 직선형 해치 또는 닫힌 폴리선을 선택하세요.");
            var coordinates = entity.Points.Select(p => new Coordinate(p[0], p[1])).ToArray();
            if (entity.Type != "Line" && (coordinates.Length < 4 ||
                !GeometryFactory.Default.CreateLineString(coordinates).IsRing))
                throw new ArgumentException("교차하지 않는 닫힌 해치 또는 닫힌 폴리선을 선택하세요.");
            for (var i = 1; i < coordinates.Length; ++i)
            {
                var a = coordinates[i - 1];
                var b = coordinates[i];
                if (a.Equals2D(b)) continue;
                edges.Add(a.CompareTo(b) < 0 ? (a, b) : (b, a));
                ++total;
            }
        }
        var factory = GeometryFactory.Default;
        var merger = new LineMerger();
        foreach (var (a, b) in edges) merger.Add(factory.CreateLineString([a, b]));
        var loops = merger.GetMergedLineStrings();
        if (loops.Count != 1 || loops.Single() is not LineString { IsRing: true } ring || ring.NumPoints < 4)
            throw new ArgumentException("한 면의 외곽선만 선택하세요. 열린 선, 분기, 교차 또는 내부 경계를 확인하세요.");
        var polygon = factory.CreatePolygon(ring.Coordinates);
        if (!polygon.IsValid || !double.IsFinite(polygon.Area) || polygon.Area <= 0)
            throw new ArgumentException("선택한 경계의 면적을 확인할 수 없습니다.");
        polygon.Normalize();
        var key = Convert.ToHexString(SHA256.HashData(polygon.AsBinary()));
        return new { area = polygon.Area, elevation, key, duplicateEdges = total - edges.Count };
    }
}
