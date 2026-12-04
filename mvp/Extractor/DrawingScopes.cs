using ACadSharp;
using ACadSharp.Entities;
using System.Text.RegularExpressions;

internal static class DrawingScopes
{
    private static readonly Regex IndexTitle = new(@"^(?:도면)?(?:목록표?|일람표)$");
    private static readonly Regex FrameLayer = new(@"TITLE.?BLOCK|BORDER|(?:^|\s)FORM$|도곽|도각", RegexOptions.IgnoreCase);
    private static readonly Regex GlassNote = new(@"유리.*(?:필름|\d\s*T)|(?:접합|강화)\s*유리", RegexOptions.IgnoreCase);

    public static (List<DrawingScope> Scopes, List<PendingItem> PendingItems) Build(
        List<Record> entities, CadDocument doc, InsertIndex inserts, Func<Entity, Record> extract)
    {
        var frames = new List<double[]>();
        frames.AddRange(FindFrames(entities));
        var frameDefinitions = doc.BlockRecords.ToDictionary(
            block => block.Handle.ToString("X"),
            block => FindFrames(block.Entities.Where(e => FrameLayer.IsMatch(e.Layer.Name)).Select(extract)).ToArray());
        foreach (var instance in inserts.Instances.Where(instance => instance.Visible))
        {
            var m = instance.WorldTransform;
            if (m[1] != 0 || m[4] != 0 || m[0] == 0 || m[5] == 0) continue;
            if (!frameDefinitions.TryGetValue(instance.Definition, out var localFrames)) continue;
            foreach (var bounds in localFrames)
            {
                var x1 = m[0] * bounds[0] + m[3];
                var y1 = m[5] * bounds[1] + m[7];
                var x2 = m[0] * bounds[2] + m[3];
                var y2 = m[5] * bounds[3] + m[7];
                double[] transformed = [Math.Min(x1, x2), Math.Min(y1, y2), Math.Max(x1, x2), Math.Max(y1, y2)];
                if (transformed.All(double.IsFinite)) frames.Add(transformed);
            }
        }

        var texts = entities.Where(e => e.Visible && e.Points.Length > 0 && e.Text is { Length: > 0 }
            && e.Type is nameof(TextEntity) or nameof(MText)).ToList();
        var titles = texts.Select(e => (Entity: e, Text: Normalize(e.Text!)))
            .Select(t => (t.Entity, t.Text, Kind: GetKind(t.Text)))
            .Where(t => t.Kind is not null).ToList();
        var indexFrames = frames.Where(frame => titles.Any(t => t.Kind == "index" && Contains(frame, t.Entity))).ToList();
        var scopes = new List<DrawingScope>();
        var pending = new List<PendingItem>();
        foreach (var (entity, title, kind) in titles)
        {
            if (kind != "index" && indexFrames.Any(frame => Contains(frame, entity))) continue;
            var frame = frames.Where(b => Contains(b, entity)).MinBy(Area);
            var scope = new DrawingScope("scope-" + entity.Handle, entity.Text!.Trim(), entity.Handle, frame, GetPhase(title), kind!);
            scopes.Add(scope);
        }

        // Material annotations are evidence of a specification, not a measurable area.
        var titleByHandle = texts.ToDictionary(e => e.Handle);
        var materialNotes = texts.Where(e => GlassNote.IsMatch(e.Text!)).Select(note =>
            (Note: note, Scope: FindEnclosingView(note, scopes, titleByHandle)));
        foreach (var group in materialNotes.Where(pair => pair.Scope is not null && pair.Scope.Phase != "before")
                     .GroupBy(pair => pair.Scope!))
        {
            pending.Add(new("유리 재료 주기", "표기한 재료의 설치 경계와 측정면을 확인하세요.",
                [group.Key.Handle, .. group.Select(pair => pair.Note.Handle).Where(h => h != group.Key.Handle)],
                group.Key.Id));
        }
        return (scopes, pending);
    }

    public static DrawingScope? FindEnclosingView(Record note, IEnumerable<DrawingScope> scopes,
        IReadOnlyDictionary<string, Record> titlesByHandle)
    {
        return scopes.Where(scope => scope.Kind != "index" && scope.Bounds is not null && Contains(scope.Bounds, note))
            .MinBy(scope => (Area(scope.Bounds!), SquaredDistance(note, titlesByHandle[scope.Handle])));
    }

    private static double SquaredDistance(Record a, Record b) =>
        Math.Pow(a.Points[0][0] - b.Points[0][0], 2) + Math.Pow(a.Points[0][1] - b.Points[0][1], 2);

    private static string Normalize(string text) => Regex.Replace(text, @"\s+", "");

    private static string? GetKind(string title)
    {
        if (IndexTitle.IsMatch(title)) return "index";
        if (title.Contains("단면") && (title.Contains("단면도") || title.Contains("상세도"))) return "section";
        if (title.Contains("상세도")) return "detail";
        if (Regex.IsMatch(title, @"평면도|배치도")) return "plan";
        if (Regex.IsMatch(title, @"입면도|정면도|측면도|후면도")) return "elevation";
        return Regex.IsMatch(title, @"설치도|설치위치도") ? "installation" : null;
    }

    private static string GetPhase(string title)
    {
        bool before = title.Contains("공사전");
        bool after = title.Contains("공사후");
        if (before && (after || Regex.IsMatch(title, @"공사전(?:[,·/및~]|과)?후"))) return "both";
        if (before) return "before";
        return after ? "after" : "unknown";
    }

    private static bool Contains(double[] b, Record e) =>
        b[0] <= e.Points[0][0] && e.Points[0][0] <= b[2]
        && b[1] <= e.Points[0][1] && e.Points[0][1] <= b[3];

    private static double Area(double[] b) => (b[2] - b[0]) * (b[3] - b[1]);

    private static IEnumerable<double[]> FindFrames(IEnumerable<Record> records)
    {
        var geometry = records.Where(e => e.Visible && FrameLayer.IsMatch(e.Layer) && e.Points.Length > 1).ToList();
        foreach (var polyline in geometry.Where(e => e.Type == nameof(LwPolyline) && e.Points.Length == 5
            && e.Points[0].SequenceEqual(e.Points[^1])))
        {
            var edges = polyline.Points.Zip(polyline.Points.Skip(1)).ToList();
            if (Rectangle(edges) is { } rectangle) yield return rectangle;
        }
        foreach (var layer in geometry.Where(e => e.Type == nameof(Line)).GroupBy(e => e.Layer))
        {
            if (Rectangle(layer.Select(e => (e.Points[0], e.Points[1])).ToList()) is { } rectangle)
                yield return rectangle;
        }
    }

    private static double[]? Rectangle(List<(double[] First, double[] Second)> edges)
    {
        if (edges.Count < 4) return null;
        var points = edges.SelectMany(edge => new[] { edge.First, edge.Second }).ToList();
        var x1 = points.Min(p => p[0]);
        var y1 = points.Min(p => p[1]);
        var x2 = points.Max(p => p[0]);
        var y2 = points.Max(p => p[1]);
        var tolerance = Math.Min(x2 - x1, y2 - y1) * 1e-6;
        if (!(tolerance > 0)) return null;
        bool HasEdge(int axis, double at, double from, double to) => edges.Any(edge =>
            Math.Abs(edge.First[axis] - at) <= tolerance && Math.Abs(edge.Second[axis] - at) <= tolerance
            && Math.Abs(Math.Min(edge.First[1-axis], edge.Second[1-axis]) - from) <= tolerance
            && Math.Abs(Math.Max(edge.First[1-axis], edge.Second[1-axis]) - to) <= tolerance);
        return HasEdge(0, x1, y1, y2) && HasEdge(0, x2, y1, y2)
            && HasEdge(1, y1, x1, x2) && HasEdge(1, y2, x1, x2) ? [x1, y1, x2, y2] : null;
    }
}

internal sealed record DrawingScope(string Id, string Title, string Handle, double[]? Bounds, string Phase, string Kind);
internal sealed record PendingItem(string Item, string Reason, string[] Handles, string Scope);
