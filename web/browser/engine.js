let worker;
let nextId = 0;
const requests = new Map();

function closeWorker(error) {
  if (!worker) return;
  worker.terminate();
  worker = undefined;
  for (const { reject } of requests.values()) reject(error);
  requests.clear();
}

function createWorker() {
  const instance = new Worker(new URL('./engine-worker.js', import.meta.url), { type: 'module' });
  instance.onmessage = ({ data: { id, result, error } }) => {
    const request = requests.get(id);
    if (!request) return;
    requests.delete(id);
    if (error) request.reject(new Error(error));
    else request.resolve(result);
  };
  instance.onerror = event => {
    if (worker === instance) closeWorker(new Error(event.message || 'DWG 엔진을 실행할 수 없습니다.'));
  };
  instance.onmessageerror = () => {
    if (worker === instance) closeWorker(new Error('DWG 엔진 응답을 읽을 수 없습니다.'));
  };
  return instance;
}

function send(payload) {
  worker ??= createWorker();
  return new Promise((resolve, reject) => {
    const id = ++nextId;
    requests.set(id, { resolve, reject });
    try {
      worker.postMessage({ id, ...payload });
    } catch (error) {
      requests.delete(id);
      reject(error);
    }
  });
}

export async function extract(file) {
  return send({ file });
}

export async function measureBoundary(entities) {
  return send({ entities });
}

export function stopEngine() {
  closeWorker(new DOMException('DWG 작업이 취소되었습니다.', 'AbortError'));
}
