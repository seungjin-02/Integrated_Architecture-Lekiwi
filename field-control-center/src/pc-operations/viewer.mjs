import { createRawEvents } from './raw-events.js';
import { createExportReader, MAX_EXPORT_BYTES } from './export-reader.mjs';

const input = document.querySelector('#sourceFile');
const status = document.querySelector('#fileState');
const root = document.querySelector('#rawApp');
let generation = 0, view;
input.addEventListener('change', async () => {
  const mine = ++generation;
  view?.deactivate();
  root.replaceChildren();
  const file = input.files[0];
  if (!file) {
    status.textContent = '조회할 파일을 선택하세요.';
    return;
  }
  try {
    if (file.size > MAX_EXPORT_BYTES) throw Error('2 MiB 이하의 운영 기록 파일을 선택하세요.');
    const data = JSON.parse(await file.text());
    if (mine !== generation) return;
    view = createRawEvents(root, createExportReader(data));
    status.textContent = file.name;
    view.activate();
  } catch (error) {
    if (mine === generation) status.textContent = error instanceof SyntaxError
      ? 'JSON 파일을 읽을 수 없습니다.' : error.message;
  }
});
