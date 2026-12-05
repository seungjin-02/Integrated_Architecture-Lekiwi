// The page uses the packaged assets. Every socket and HTTP request is intercepted.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

async function verifyFieldMatrix(page){
  const sizes=[[320,568],[360,740],[390,844],[667,375],[844,390]];
  const tasks={drive:'#arm',record:'#mappingStart',autonomy:'#navStart','pick-place':'#pickMotionStart',system:'#operationsRefresh'};
  const profiles=[
    {name:'default',font:16,motion:'no-preference',colors:'none'},
    {name:'large-text',font:24,motion:'no-preference',colors:'none'},
    {name:'reduced-motion',font:16,motion:'reduce',colors:'none'},
    {name:'large-text-high-contrast',font:24,motion:'no-preference',colors:'active'},
  ];
  const cdp=await page.context().newCDPSession(page);
  const original=page.viewportSize(),failures=[];
  let checked=0;
  try{
    for(const [width,height] of sizes){
      await page.setViewportSize({width,height});
      for(const {name,font,motion,colors} of profiles){
        await cdp.send('Page.setFontSizes',{fontSizes:{standard:font}});
        await page.emulateMedia({reducedMotion:motion,forcedColors:colors});
        for(const [tab,action] of Object.entries(tasks)){
          await page.locator('[data-screen="'+tab+'"]').tap();
          const errors=await page.evaluate(({tab,action,font,motion,colors})=>{
            const errors=[],button=document.querySelector(action),stop=document.querySelector('#stop');
            function checkStop(){
              const r=stop.getBoundingClientRect();
              return !stop.disabled&&r.width>=44&&r.height>=44&&r.top>=0&&r.bottom<=innerHeight+1&&
                stop.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
            }
            if(parseFloat(getComputedStyle(document.documentElement).fontSize)!==font||
              !matchMedia('(prefers-reduced-motion: '+motion+')').matches||!matchMedia('(forced-colors: '+colors+')').matches)errors.push('display profile');
            if(document.querySelector('[data-screen="'+tab+'"]').getAttribute('aria-current')!=='page')errors.push('selected tab');
            if(!checkStop())errors.push('stop at tab entry');
            button.scrollIntoView({block:'center',behavior:'instant'});
            const r=button.getBoundingClientRect();
            if(!button.checkVisibility()||r.width<1||r.height<1||!button.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))errors.push('action obscured');
            if(!checkStop())errors.push('stop at task action');
            if(document.documentElement.scrollWidth>innerWidth)errors.push('horizontal overflow');
            if(document.querySelector('#rackTraining summary').checkVisibility())errors.push('training visible');
            return errors;
          },{tab,action,font,motion,colors});
          checked++;
          if(errors.length)failures.push(width+'x'+height+' '+name+' '+tab+': '+errors.join(', '));
        }
      }
    }
  }finally{
    await cdp.send('Page.setFontSizes',{fontSizes:{standard:16}});await cdp.detach();
    await page.emulateMedia({reducedMotion:null,forcedColors:null});
    await page.setViewportSize(original);await page.locator('[data-screen=drive]').tap();
  }
  assert.equal(checked,100);assert.deepEqual(failures,[]);
  console.log('PASS 100 field UI states: five viewports × four display profiles × five tasks; stop and task hit tests, fit, training isolation');
}

async function verifyViewport(browser, routes, width) {
  const touch=width<760;
  const page = await browser.newPage({viewport: {width, height: touch?680:844},hasTouch:touch,isMobile:touch});
  const posts = [], errors = [], subscriptions = [], teleop = [];
  let diagnosticsGets=0;
  let operationsGets=0, operationsCode=200;
  const operations = {enabled:false,running:false,last_observed_at:null,recent:[],dropped:0,write_failures:0,error:null};
  const sockets = [];
  let status = null;
  const payload = {
    mode: 'navigation', control: {holder: {client_id: 'peer'}},
    motor: {ready: true}, estop: {is_latched: false}, teleop: {is_allowed: true},
    navigation: {state: 'active', distance_remaining: .37}, processes: {},
    warnings: ['LiDAR 수신 지연'],
  };
  page.on('pageerror', error => errors.push(error.message));
  const waitText = (id, text) => page.waitForFunction(
    ([id, text]) => document.getElementById(id).textContent.includes(text), [id,text]);
  async function waitChannels(expected) {
    const goal=JSON.stringify([...expected].sort());
    const until=Date.now()+4000;
    while(JSON.stringify([...(subscriptions.at(-1)??[])].sort())!==goal){
      assert(Date.now()<until, 'unexpected subscription '+JSON.stringify(subscriptions.at(-1)));
      await new Promise(resolve=>setTimeout(resolve,25));
    }
  }
  const setHidden = hidden => page.evaluate(value=>{
    Object.defineProperty(document,'hidden',{configurable:true,value});
    document.dispatchEvent(new Event('visibilitychange'));
  },hidden);
  const types = {html:'text/html',css:'text/css',js:'text/javascript',svg:'image/svg+xml'};
  let timer;
  try {
    await page.routeWebSocket('ws://field.test/ws', socket => {
      sockets.push(socket);
      socket.onMessage(raw=>{
        const packet=JSON.parse(raw);
        if(packet.type==='subscribe')subscriptions.push(packet.channels);
        if(packet.type==='teleop')teleop.push(packet);
      });
      socket.send(JSON.stringify({type:'welcome',client_id:'mine'}));
    });
    await page.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url());
      if (url.host !== 'field.test') return route.abort();
      const file = routes[url.pathname];
      if (file) return route.fulfill({body: await fs.readFile(file), contentType: types[path.extname(file).slice(1)]});
      if (req.method() !== 'GET') posts.push(url.pathname);
      if(url.pathname==='/api/mobile/diagnostics')diagnosticsGets++;
      if(url.pathname==='/api/mobile/operations'){
        operationsGets++;
        return route.fulfill({status:operationsCode,json:operations});
      }
      const replies = {'/api/maps':{maps:[]}, '/api/library':{maps:{}},
        '/api/mobile/diagnostics':{devices:{lekiwi_motor:true,ydlidar:true}},
        '/api/info':{features:{has_navigation:true},is_read_only:false}};
      return route.fulfill({json:replies[url.pathname] ?? {}});
    });
    await page.goto('http://field.test/mobile/');
    await waitText('badge','상태 수신 대기');
    assert(await page.locator('[data-dir=forward]').isDisabled());
    const base=['scan','odom','motors'];
    const cameras=width<760?['camera/top']:['camera/top','camera/left_wrist','camera/right_wrist'];
    await waitChannels([...base,...cameras]);
    status = payload;
    timer = setInterval(() => {if (status) sockets.at(-1).send(JSON.stringify({type:'status',status}));}, 80);
    await waitText('controlSummary','다른 기기가 조종 중');
    await waitText('fieldWarning','LiDAR 수신 지연');
    await waitText('fieldNav','0.37 m');
    assert(await page.locator('[data-dir=forward]').isDisabled());
    assert.equal(await page.locator('#arm').textContent(),'다른 기기 조종 중');
    if(width===320)await verifyFieldMatrix(page);
    if(touch){
      for(const screen of ['drive','record','autonomy','pick-place','system']){
        await page.locator('[data-screen="'+screen+'"]').tap();
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'horizontal overflow on '+screen);
        const stop=await page.locator('#stop').evaluate(e=>{
          const r=e.getBoundingClientRect();
          return [r.width,r.height,e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))];
        });
        assert(stop[0]>=44&&stop[1]>=44&&stop[2],'stop must stay touchable on '+screen);
        if(screen==='drive'){
          const pads=await page.locator('[data-dir]').evaluateAll(buttons=>buttons.map(e=>e.getBoundingClientRect()).map(r=>[r.width,r.height]));
          assert.equal(pads.length,6);assert(pads.every(([w,h])=>w>=44&&h>=44));
        }
        if(screen==='pick-place'){
          assert(await page.locator('#pickMotionStart').isVisible());
          assert(await page.locator('#rackHandoffStart').isVisible());
          assert(await page.locator('#rackTraining summary').isHidden());
          assert(await page.locator('#rackDemoStart').isHidden());
          assert(await page.locator('#alignmentStart').isHidden());
        }
      }
      await page.locator('[data-screen=drive]').tap();
    }
    const operationsBefore=operationsGets;
    await page.locator('[data-screen=record]').click();
    await waitChannels([...base,'map']);
    await page.locator('[data-screen=autonomy]').click();
    await waitChannels([...base,'map','plan']);
    await page.locator('[data-screen=drive]').click();
    await waitChannels([...base,...cameras]);
    status.processes.navigation={state:'running',map:'fixture'};
    await waitChannels([...base,'map','plan',...cameras]);
    await setHidden(true);
    await waitChannels([...base,'map','plan']);
    const count=diagnosticsGets;
    await new Promise(resolve=>setTimeout(resolve,5150));
    assert.equal(diagnosticsGets,count,'background tab should not refresh diagnostics');
    await setHidden(false);
    await waitChannels([...base,'map','plan',...cameras]);
    status.processes.navigation={state:'stopped'};
    await waitChannels([...base,...cameras]);
    status.control.holder.client_id='mine';
    await waitText('controlSummary','이 기기가 조종 중');
    const forward=page.locator('[data-dir=forward]');
    await forward.click();
    await page.waitForFunction(()=>document.querySelector('[data-dir=forward]').getAttribute('aria-pressed')==='true');
    const until=Date.now()+2000;
    while(!teleop.some(packet=>packet.x>0)){
      assert(Date.now()<until,'forward must produce a positive command');
      await new Promise(resolve=>setTimeout(resolve,20));
    }
    status.control.holder.client_id='peer';
    await waitText('controlSummary','다른 기기가 조종 중');
    assert.equal(await forward.getAttribute('aria-pressed'),'false','losing ownership must clear the active direction');
    const from=teleop.length;
    status.control.holder.client_id='mine';
    await waitText('controlSummary','이 기기가 조종 중');
    await new Promise(resolve=>setTimeout(resolve,175));
    assert(teleop.slice(from).some(packet=>packet.x===0),'restored owner keeps neutral heartbeat');
    assert(!teleop.slice(from).some(packet=>packet.x>0),'regaining control must not replay old input');
    status.estop.is_latched=true;
    await waitText('controlSummary','이 기기가 조종 중');
    await waitText('fieldWarning','비상 정지');
    assert(await forward.isDisabled(),'latched stop overrides an older positive teleop status');
    assert.equal(operationsGets,operationsBefore,'the field home and mapping screens require no journal read');
    await page.locator('[data-screen=system]').click();
    await waitChannels(base);
    assert(await page.locator('#stop').isVisible());
    const voltage = page.locator('#systemFacts dt').filter({hasText:'저전압'}).locator('+ dd');
    assert.equal(await voltage.textContent(),'미확인');
    await waitText('operationsState','꺼져');
    assert.equal(await page.locator('#operationsExport').isVisible(),false);
    assert.match(await page.locator('#lastStatusTime').getAttribute('datetime'),/^\d{4}-\d\d-\d\dT/);
    operations.enabled=true;operations.running=true;
    await page.locator('#operationsRefresh').click();
    await waitText('operationsState','최근 장애 없음');
    operations.running=false;
    operations.last_observed_at='2026-12-05T06:31:00Z';
    operations.dropped=3;operations.write_failures=1;
    operations.recent=Array.from({length:5},(_,i)=>({event_id:'fault-'+i,occurred_at:'2026-12-05T06:30:00Z',
      stage:'navigation.result',outcome:'aborted',reason_code:'nav_aborted',payload:{severity:'error'}}));
    await page.locator('#operationsRefresh').click();
    await waitText('operationsState','중지');
    await waitText('operationsLoss','3');
    assert.equal(await page.locator('#recentFaults li').count(),3);
    assert.equal(await page.locator('#operationsExport').getAttribute('href'),'/api/mobile/operations/export');
    operationsCode=404;
    await page.locator('#operationsRefresh').click();
    await waitText('operationsState','조회할 수 없');
    assert.equal(await page.locator('#recentFaults li').count(),0);
    assert.equal(await page.locator('#operationsExport').isVisible(),false);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
    status=null;
    await waitText('badge','연결 끊김');
    await waitText('controlSummary','제어권 미확인');
    assert(await page.locator('#fieldWarning').isHidden());
    await waitText('badge','상태 수신 대기');
    assert(sockets.length>=2);
    assert.deepEqual(posts,[]);
    assert.deepEqual(errors,[]);
    console.log('PASS field status, ownership, stop, channel demand, hidden navigation, diagnostic polling, reconnect and layout at '+width+' px');
  } finally {
    clearInterval(timer);
    await page.close();
  }
}

async function verifyOfflineTraining(browser,file){
  const page=await browser.newPage({viewport:{width:320,height:680},hasTouch:true,isMobile:true});
  const external=[],errors=[];
  page.on('request',req=>{if(/^https?:/.test(req.url()))external.push(req.url());});
  page.on('websocket',socket=>external.push(socket.url()));
  page.on('pageerror',error=>errors.push(error.message));
  try{
    await page.goto(pathToFileURL(path.resolve(file)).href);
    await page.getByRole('button',{name:'픽 앤 플레이스',exact:true}).tap();
    await page.locator('#rackTraining summary').tap();
    assert(await page.locator('#rackDemoScenario').isVisible());
    await page.locator('#alignmentStart').tap();
    await page.waitForFunction(()=>document.querySelector('#alignmentStatus').textContent.includes('가상 정렬 완료'));
    await page.locator('#alignmentReset').tap();
    assert(await page.locator('#alignmentStart').isEnabled());
    assert.deepEqual(external,[]);assert.deepEqual(errors,[]);
    console.log('PASS offline training, alignment and reset without external requests');
  }finally{await page.close();}
}

(async()=>{
  const routes=JSON.parse(await fs.readFile(process.env.PICK_BUNDLE_WEB_ROUTES,'utf8'));
  const browser=await chromium.launch({channel:'chrome', headless:true});
  try {
    if(process.env.PICK_BUNDLE_DEMO)await verifyOfflineTraining(browser,process.env.PICK_BUNDLE_DEMO);
    for(const widths of [[320,360],[390,1200]])await Promise.all(widths.map(width=>verifyViewport(browser,routes,width)));
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
