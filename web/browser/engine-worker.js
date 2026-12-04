let runtime;

async function loadDrawingEngine() {
  const { dotnet } = await import('./runtime/_framework/dotnet.js');
  const { getAssemblyExports, getConfig } = await dotnet.create();
  const { BrowserDrawing } = await getAssemblyExports(getConfig().mainAssemblyName);
  return BrowserDrawing;
}

self.addEventListener('message', async ({ data }) => {
  const { id, file, entities } = data;
  try {
    const engine = await (runtime ??= loadDrawingEngine());
    const json = file
      ? engine.Extract(new Uint8Array(await file.arrayBuffer()), file.name)
      : engine.MeasureBoundary(JSON.stringify(entities));
    self.postMessage({ id, result: JSON.parse(json) });
  } catch (error) {
    self.postMessage({ id, error: error.message || String(error) });
  }
});
