const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { execFileSync } = require('node:child_process');
const { pathToFileURL } = require('node:url');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

async function verifyStandalone(browser, events) {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'lekiwi-offline-'));
  const htmlFile = path.join(directory, 'viewer.html');
  const page = await browser.newPage();
  try {
    const builder = path.join(__dirname, '../pc-operations/build_offline.py');
    execFileSync(process.env.LEKIWI_TEST_PYTHON || 'python', ['-B', builder, htmlFile]);
    const url = pathToFileURL(htmlFile).href;
    const requests = [], errors = [];
    page.on('request', request => requests.push(request.url()));
    page.on('pageerror', error => errors.push(error.message));
    await page.route(/^https?:/, route => {
      errors.push('unexpected network request');
      return route.abort();
    });
    await page.goto(url);
    assert.match(await page.locator('meta[http-equiv="Content-Security-Policy"]').getAttribute('content'), /connect-src 'none'/);
    const upload = (name, content) => page.locator('#sourceFile').setInputFiles({
      name, mimeType: 'application/json', buffer: Buffer.from(content),
    });
    const rows = page.locator('.raw-row');
    await upload('empty.json', JSON.stringify({ schema_version: 1, events: [] }));
    await page.getByText('수집된 원본 이벤트가 없습니다.').waitFor();
    for (const content of ['', '{broken']) {
      await upload('bad.json', content);
      await page.getByText('JSON 파일을 읽을 수 없습니다.').waitFor();
      assert.equal(await rows.count(), 0);
    }
    await upload('rack.json', JSON.stringify({schema_version: 1, events}));
    const observation = page.getByRole('region', {name: 'Nav2 최근 기록'});
    await observation.getByRole('button', {name: '최근 목표 상태 상세 · 지도 목표 도착'}).click();
    await page.locator('#rawDetail .raw-facts').waitFor();
    assert.match(await page.locator('#rawDetail .raw-facts').innerText(), /succeeded/);
    const sample = path.join(__dirname, '../pc-operations/examples/nav-goal-rejected.json');
    const sampleBytes = await fs.readFile(sample, 'utf8');
    const rejected = JSON.parse(sampleBytes).events.filter(row => row.stage === 'navigation.state' && row.outcome === 'rejected');
    assert.equal(rejected.length, 1);
    assert(rejected[0].operation_id);
    await upload('nav-goal-rejected.json', sampleBytes);
    await observation.getByRole('button', {name: '목표 요청 상세 · 요청 관측'}).waitFor();
    assert.match(await page.locator('#rawHealth').innerText(), /읽기 오류 행 0/);
    assert.match(await page.locator('#rawHealth').innerText(), /한국 시각과 경과 시간으로 복원/);
    await observation.getByRole('button', {name: '주행 프로세스 상세 · 정지'}).waitFor();
    assert.match(await observation.innerText(), /동작 ID가 일치합니다/);
    await observation.getByRole('button', {name: '최근 목표 상태 상세 · Nav2 거부'}).click();
    await page.waitForFunction(id => document.querySelector('#rawDetail').innerText.includes(id), rejected[0].operation_id);
    assert.equal(await rows.locator('.raw-outcome').getByText('rejected', {exact: true}).count(), 1);
    assert.deepEqual(requests, [url]);
    assert.deepEqual(errors, []);
    assert.deepEqual(await fs.readdir(directory), ['viewer.html']);
    console.log('PASS standalone file:// single HTML, empty/malformed recovery, field rejection and matching goal ID, zero subresource requests.');
  } finally {
    await page.close();
    await fs.rm(htmlFile, {force: true});
    await fs.rmdir(directory);
  }
}

async function main() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const origin = 'http://pc.test', folder = path.join(__dirname, '../pc-operations');
    const errors = [], unexpected = [];
    const page = await browser.newPage();
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      const assets = ['index.html', 'viewer.mjs', 'export-reader.mjs', 'monitor.css', 'raw-events.js', 'raw-contract.js'];
      const file = url.pathname.slice(1);
      if (url.origin !== origin || !assets.includes(file) || route.request().method() !== 'GET') {
        unexpected.push(url.href);
        return route.abort();
      }
      const type = file.endsWith('.css') ? 'text/css' : file.endsWith('.html') ? 'text/html' : 'text/javascript';
      return route.fulfill({ contentType: type, body: await fs.readFile(path.join(folder, file)) });
    });
    await page.goto(origin + '/index.html');
    const now = '2026-12-05T00:00:00.000Z', trace = 'local-pair';
    const event = (id, stage, outcome) => ({
      event_id: id, run_id: 'run-a', sequence: Number(id.slice(1)), source: 'native_engine',
      occurred_at: now, observed_at: now, schema_version: 1, stage, outcome,
      trace_id: stage.startsWith('command.') ? trace : null,
      command_id: stage.startsWith('command.') ? trace : null, payload: { severity: 'warn' },
    });
    const events = [event('e1', 'command.request', 'requested'), event('e2', 'command.result', 'rejected'),
      {...event('e3', 'navigation.result', 'aborted'), reason_code: 'no_progress'},
      event('e4', 'process.navigation', 'failed')];
    const upload = buffer => page.locator('#sourceFile').setInputFiles({ name: 'field.json', mimeType: 'application/json', buffer });
    await upload(Buffer.from(JSON.stringify({ schema_version: 1, events, health: { dropped: 2 } })));
    const rows = page.locator('.raw-row');
    await rows.last().waitFor();
    assert.equal(await rows.count(), 4);
    assert.match(await page.locator('#rawHealth').innerText(), /누락 2/);
    const observation = page.getByRole('region', {name: 'Nav2 최근 기록'});
    assert.match(await observation.innerText(), /이동 진행을 확인하지 못함/);
    await observation.getByRole('button', {name: '최근 목표 상태 상세 · 도착 전 중단'}).click();
    await page.waitForFunction(() => document.querySelector('#rawDetail').innerText.includes('no_progress'));
    await page.getByRole('button', {name: '닫기'}).click();
    await page.getByRole('button', { name: 'e2 원본 상세' }).click();
    await page.getByText('같은 실행의 전후 기록').waitFor();
    assert.match(await page.locator('#rawDetail .raw-facts').innerText(), /rejected/);
    await page.locator('#raw-trace_id').fill(trace);
    await page.getByRole('button', { name: '조회 · 새로고침' }).click();
    await page.waitForFunction(() => document.querySelectorAll('.raw-row').length === 2);
    await upload(Buffer.from('{incomplete'));
    await page.getByText('JSON 파일을 읽을 수 없습니다.').waitFor();
    assert.equal(await rows.count(), 0);
    let standaloneEvents = [event('e1', 'navigation.result', 'succeeded'), event('e2', 'process.navigation', 'failed')];
    if (process.env.LEKIWI_TEST_PYTHON) {
      const folder = await fs.mkdtemp(path.join(os.tmpdir(), 'lekiwi-export-'));
      const file = path.join(folder, 'real-journal.json');
      try {
        execFileSync(process.env.LEKIWI_TEST_PYTHON, ['-B', path.join(__dirname, 'export_fixture.py'), file]);
        const before = await fs.readFile(file);
        const report = JSON.parse(before);
        standaloneEvents = report.events;
        const operation = report.events.find(row => row.stage === 'navigation.state').operation_id;
        assert.equal(operation, '0123456789abcdef0123456789abcdef');
        await page.locator('#sourceFile').setInputFiles(file);
        await page.waitForFunction(n => document.querySelectorAll('.raw-row').length === n, report.events.length);
        await page.locator('#raw-operation_id').fill(operation);
        await page.getByRole('button', { name: '조회 · 새로고침' }).click();
        await page.waitForFunction(() => document.querySelectorAll('.raw-row').length === 2);
        const finish = report.events.find(row => row.outcome === 'succeeded');
        assert.match(await observation.innerText(), /지도 목표 도착/);
        assert.match(await observation.innerText(), /동작 ID가 일치합니다/);
        await page.getByRole('button', { name: finish.event_id + ' 원본 상세' }).click();
        await page.getByText('같은 실행의 전후 기록').waitFor();
        const detail = await page.locator('#rawDetail .raw-facts').innerText();
        assert(detail.includes(operation) && detail.includes('succeeded') && detail.includes(finish.event_id));
        assert.deepEqual(await fs.readFile(file), before);
        console.log('PASS real journal → HTTP export bytes → Chrome file input → exact Nav2 UUID and terminal status.');
      } finally {
        await fs.rm(file, {force: true});
        await fs.rmdir(folder);
      }
    }
    assert.deepEqual(errors, []);
    assert.deepEqual(unexpected, []);
    await verifyStandalone(browser, standaloneEvents);
    console.log('PASS Chrome PC import, event details, timeline context, trace filtering and corrupt-file recovery. No API or network requests.');
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
