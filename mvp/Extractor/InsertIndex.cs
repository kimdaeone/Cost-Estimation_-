using ACadSharp;
using ACadSharp.Entities;
using ACadSharp.Tables;

internal sealed class InsertIndex
{
    public string Convention => "각 worldTransform은 행 우선 3×4 행렬이다. 블록 로컬 좌표 [x,y,z,1]에 곱하면 모형 좌표를 얻는다.";
    public Dictionary<string, object> Definitions { get; } = [];
    public List<InsertInstance> Instances { get; } = [];
    public Dictionary<string, int> Skipped { get; } = [];
    private int visited;
    private const int Limit = 100_000;

    public static InsertIndex Build(CadDocument doc)
    {
        var index = new InsertIndex();
        double[] identity = [1,0,0,0, 0,1,0,0, 0,0,1,0];
        foreach (var insert in doc.Entities.OfType<Insert>())
            index.Add(insert, "", identity, new HashSet<ulong>(), true);
        return index;
    }

    private void Add(Insert insert, string prefix, double[] parent, HashSet<ulong> active, bool parentVisible)
    {
        if (++visited > Limit) { Skip("전개 한도 초과"); return; }
        var block = insert.Block;
        if (block is null) { Skip("블록 정의 없음"); return; }
        if (active.Count >= 32 || !active.Add(block.Handle)) { Skip("중첩 한도 또는 순환 참조"); return; }
        try
        {
            var key = block.Handle.ToString("X");
            if (!Definitions.ContainsKey(key))
                Definitions.Add(key, new {
                    name=block.Name,
                    childHandles=block.Entities.Select(e=>e.Handle.ToString("X")).ToArray()
                });
            var normal = insert.Normal;
            var length = Math.Sqrt(normal.X*normal.X + normal.Y*normal.Y + normal.Z*normal.Z);
            if (!double.IsFinite(length) || length == 0) { Skip("유효하지 않은 돌출 방향"); return; }
            var z = new[] {normal.X/length, normal.Y/length, normal.Z/length};
            // DXF arbitrary-axis algorithm. The two directions are perpendicular to Z.
            var x = Math.Abs(z[0]) < 1.0/64 && Math.Abs(z[1]) < 1.0/64
                ? new[] {z[2], 0, -z[0]} : new[] {-z[1], z[0], 0};
            var xLength = Math.Sqrt(x.Sum(v => v*v));
            for (int i=0; i<3; i++) x[i] /= xLength;
            double[] y = [z[1]*x[2]-z[2]*x[1],z[2]*x[0]-z[0]*x[2],z[0]*x[1]-z[1]*x[0]];
            var c = Math.Cos(insert.Rotation);
            var s = Math.Sin(insert.Rotation);
            var origin = block.BlockEntity.BasePoint;
            var pos = insert.InsertPoint;
            bool visible = parentVisible && !insert.IsInvisible && insert.Layer.IsOn && !insert.Layer.Flags.HasFlag(LayerFlags.Frozen);
            int rows = Math.Max(1,(int)insert.RowCount), columns=Math.Max(1,(int)insert.ColumnCount);
            for(int r=0;r<rows;r++) for(int col=0;col<columns;col++)
            {
                if (Instances.Count >= Limit || visited > Limit) { Skip("전개 한도 초과"); return; }
                var local = new double[12];
                for(int k=0;k<3;k++) {
                    var rx=x[k]*c+y[k]*s;
                    var ry=-x[k]*s+y[k]*c;
                    local[4*k]=rx*insert.XScale;
                    local[4*k+1]=ry*insert.YScale;
                    local[4*k+2]=z[k]*insert.ZScale;
                    local[4*k+3]=x[k]*pos.X+y[k]*pos.Y+z[k]*pos.Z
                        +rx*col*insert.ColumnSpacing+ry*r*insert.RowSpacing
                        -local[4*k]*origin.X-local[4*k+1]*origin.Y-local[4*k+2]*origin.Z;
                }
                var world=Compose(parent,local);
                if(world.Any(v=>!double.IsFinite(v))) { Skip("유효하지 않은 블록 좌표"); continue; }
                var path = prefix + insert.Handle.ToString("X") + (rows* (long)columns > 1 ? $"[{r},{col}]" : "");
                Instances.Add(new InsertInstance(path, key, world, visible));
                foreach(var child in block.Entities.OfType<Insert>()) Add(child,path+"/",world,active,visible);
            }
        }
        finally { active.Remove(block.Handle); }
    }

    private static double[] Compose(double[] a, double[] b)
    {
        var t = new double[12];
        for (int r=0;r<3;r++) for(int c=0;c<4;c++)
            t[r*4+c]=a[r*4]*b[c]+a[r*4+1]*b[4+c]+a[r*4+2]*b[8+c]+(c==3?a[r*4+3]:0);
        return t;
    }

    private void Skip(string reason) => Skipped[reason] = Skipped.GetValueOrDefault(reason) + 1;
}

internal sealed record InsertInstance(string Path, string Definition, double[] WorldTransform, bool Visible);
