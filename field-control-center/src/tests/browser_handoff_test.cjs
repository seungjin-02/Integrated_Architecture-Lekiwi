// Run against an intercepted origin. Every API and WebSocket stays inside this test.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

const mapName = 'rack-fixture.yaml';
const home = {x: 0, y: 0, yaw: Math.PI};
const status = {
  mode: 'navigation', control: {holder: {client_id: 'test-client'}},
  estop: {is_latched: false}, motor: {ready: true},
  teleop: {is_allowed: false, pads: {drive: {levels: [[.1,.2]]}, mapping: {levels: [[.1,.2]]}}},
  processes: {bringup: {state: 'running'}, navigation: {state: 'running', map: mapName, pid: 1},
    mapping: {state: 'stopped'}, save_map: {state: 'idle'}},
  pose: {map: {...home}, odom: {...home}}, odom: {...home,vx:0,vy:0,wz:0}, ages: {scan:0,odom:0,motor_states:0},
  navigation: {is_localized: true, state: 'idle'},
  zmq_host: {session: 'active', age: 0},
  teleop_arm: {is_follower_present:true, follower: {robot_id: 'sample-arm', state: 'idle'}, follower_age: 0, is_session_active: false, leader: {is_relaying: false}},
  motors: Array.from({length: 6}, (_, i) => ({id: i+1, online: true, torque_enabled: true})),
};

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const timers = new Set();
  try {
    const bundleRoutes = JSON.parse(await fs.readFile(process.env.PICK_BUNDLE_WEB_ROUTES, 'utf8'));
    const assetTypes = {'html':'text/html','js':'text/javascript','css':'text/css','svg':'image/svg+xml'};
    const width=Number(process.env.PICK_BUNDLE_VIEWPORT_WIDTH)||1200;
    const page = await browser.newPage({viewport:{width,height:width<760?680:920},hasTouch:width<760,isMobile:width<760});
    const errors = [], goals = [], posts = [], subscriptions = [];
    let delayedPreview;
    const arm = {ok:true,phase:'idle',run_id:'',message:''};
    status.motors.push(...[7,8,9].map(id=>({id,online:true,torque_enabled:false})));
    page.on('pageerror', err => errors.push(err.message));
    const grid = await page.evaluate(() => {
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 80;
      const ctx = canvas.getContext('2d');
      ctx.fillStyle = '#fefefe';
      ctx.fillRect(0,0,80,80);
      return canvas.toDataURL('image/png').split(',')[1];
    });
    await page.routeWebSocket('ws://handoff.test/ws', socket => {
      const publish = () => socket.send(JSON.stringify({type:'status', status}));
      socket.send(JSON.stringify({type:'welcome', client_id:'test-client'}));
      socket.onMessage(message => {
        if(typeof message==='string'){
          const {type,channels}=JSON.parse(message);
          if(type==='subscribe')subscriptions.push(channels);
        }
      });
      const timer = setInterval(publish, 75);
      timers.add(timer);
      socket.onClose(() => { clearInterval(timer); timers.delete(timer); });
    });
    await page.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url());
      if (url.hostname !== 'handoff.test') return route.abort();
      if (url.pathname.startsWith('/mobile/')) {
        const file = bundleRoutes[url.pathname];
        if (!file) return route.fulfill({status:404});
        let content = await fs.readFile(file);
        if (url.pathname === '/mobile/native/connection.js') {
          const source = content.toString('utf8');
          content = source.replace(
            /const CAMERA_CHANNELS = Object\.freeze\([^\n]+\); \/\/ gateway-camera-profile/,
            'const CAMERA_CHANNELS = Object.freeze({"top":"front","left_wrist":"wrist","right_wrist":null}); // gateway-camera-profile',
          );
        }
        return route.fulfill({body:content,contentType:assetTypes[path.extname(file).slice(1)]});
      }
      if (url.pathname === '/api/maps/preview') return route.fulfill({body:Buffer.from(grid,'base64'),contentType:'image/png'});
      const read = {
        '/api/pick-motion/status': arm,
        '/api/info': {pick_motion_robot_id:'sample-arm',features:{has_navigation:true,has_motor_msgs:true},is_read_only:false},
        '/api/status': status,
        '/api/mobile/diagnostics': {devices:{lekiwi_motor:true,ydlidar:true}},
        '/api/library': {maps:{[mapName]:{label:'랙 시험 지도',route:[]}}},
        '/api/maps': {maps:[{name:mapName,modified:123,width:80,height:80,resolution:.05,origin:[-2,-2,0]}]},
      };
      if(req.method()==='GET')return route.fulfill({json:read[url.pathname] ?? {}});
      posts.push(url.pathname);
      const body = req.postDataJSON();
      if(url.pathname==='/api/pick-motion/start'){
        assert.equal(body.confirm,true);
        assert(body.request_id);
        Object.assign(arm,{phase:'picking',run_id:'browser-arm-run',request_id:body.request_id,awaiting_confirmation:true});
        status.control.holder=null;
        status.zmq_host.session='active';
        return route.fulfill({json:arm});
      }
      if(url.pathname==='/api/pick-motion/confirm'){
        assert.equal(body.run_id,arm.run_id);
        assert.equal(body.confirm,true);
        arm.phase='lifting';
        return route.fulfill({json:arm});
      }
      if(url.pathname==='/api/control/acquire'){
        status.control.holder={client_id:'test-client'};
        return route.fulfill({json:{ok:true}});
      }
      if(url.pathname==='/api/process/start'&&body.name==='navigation'){
        status.processes.navigation.state='running';
        status.motor.ready=true;
        status.navigation.is_localized=true;
        return route.fulfill({json:{ok:true}});
      }
      if(url.pathname==='/api/process/stop'&&body.name==='navigation'){
        status.processes.navigation.state='stopped';
        status.motor.ready=false;
        return route.fulfill({json:{ok:true}});
      }
      if(url.pathname==='/api/nav/preview'){
        if(delayedPreview)await delayedPreview;
        const start = {x:0,y:0}, end = body.points.at(-1);
        return route.fulfill({json:{ok:true,map:mapName,path:[start,end],legs:[[start,end]],center_margins:[.4]}});
      }
      if(url.pathname==='/api/nav/goal'){
        goals.push(body);
        status.navigation = {is_localized:true,state:'active',goal_id:'goal-'+goals.length};
        return route.fulfill({json:{ok:true,goal_id:status.navigation.goal_id}});
      }
      if(url.pathname==='/api/nav/cancel'){
        status.navigation.state='canceled';
        return route.fulfill({json:{ok:true}});
      }
      throw Error('Unexpected test mutation '+url.pathname);
    });
    await page.goto('http://handoff.test/mobile/');
    await page.getByRole('button',{name:'자율주행',exact:true}).click();
    await page.locator('#navigationMap').selectOption(mapName);
    await page.locator('#mission').selectOption('rack');
    await page.locator('#rackPick').click();
    const canvas = page.locator('#navigationView canvas');
    await canvas.scrollIntoViewIfNeeded();
    const box = await canvas.boundingBox();
    const x = box.x + box.width*.66, y = box.y + box.height*.5;
    await page.mouse.move(x,y);
    await page.mouse.down();
    await page.mouse.move(x+44,y,{steps:8});
    await page.mouse.up();
    assert.equal(goals.length,0,'dragging on the map must never send a goal');
    await page.locator('#navigationView [data-k=applyPlacement]').click();
    assert.equal(goals.length,0,'accepting the rack surface is a preview only');
    await page.locator('#rackLoaded').check();
    for(const action of ['leave','cancel']){
      let releasePreview;
      delayedPreview=new Promise(resolve=>{releasePreview=resolve;});
      const sent=page.waitForRequest(req=>new URL(req.url()).pathname==='/api/nav/preview');
      await page.locator('#missionStart:enabled').click();
      await sent;
      const cancel=page.getByRole('button',{name:'시작 요청 취소'});
      assert(await cancel.isEnabled());
      if(action==='leave'){
        await page.locator('[data-screen=drive]').click();
        await page.locator('[data-screen=autonomy]').click();
      }else if(width<760)await cancel.tap();
      else await cancel.click();
      releasePreview();delayedPreview=null;
      await page.waitForFunction(()=>document.querySelector('#pathStatus').textContent.includes('주행 가능'));
      await new Promise(resolve=>setTimeout(resolve,175));
      assert.equal(goals.length,0,'pending start must be withdrawn on '+action);
    }
    await page.locator('#rackUseForPickPlace').click();
    const held = page.locator('#rackPalletHeld'), start = page.locator('#rackHandoffStart');
    assert(await page.locator('#pickMotionCameraPanel').isVisible());
    await page.locator('#pickMotionCameraSelect').selectOption('left_wrist');
    assert(await page.locator('#pickMotionStart').isDisabled(), 'prepared Nav2 blocks arm start');
    await page.getByRole('button',{name:'자율주행',exact:true}).click();
    await page.locator('#navStop').click();
    await page.locator('[data-screen="pick-place"]').click();
    await page.locator('#pickMotionSetup').check();
    assert(await page.locator('#pickMotionStart').isDisabled(),'active PC session must block arm start');
    status.zmq_host.session='idle';
    status.teleop_arm.follower.robot_id='other-arm';
    await page.waitForFunction(() => document.querySelector('#pickMotionState').textContent.includes('등록된 팔'));
    assert(await page.locator('#pickMotionStart').isDisabled(), 'mismatched arm identity must block start');
    status.teleop_arm.follower.robot_id='sample-arm';
    await page.locator('#pickMotionStart').click();
    await page.waitForFunction(() => !document.querySelector('#pickMotionConfirm').hidden,{},{timeout:5000})
      .catch(async () => { throw Error(JSON.stringify({errors,posts,state:await page.locator('#pickMotionState').textContent()})); });
    await page.locator('#pickMotionConfirm').click();
    assert(await start.isDisabled(), 'unfinished arm work must block rack movement');
    assert.equal(goals.length,0);
    status.zmq_host.session='idle';
    Object.assign(arm,{phase:'ready',robot_id:'sample-arm',pose_verified:true,local_client_disconnected:true});
    await held.check();
    await page.locator('#pickMotionNavSetup').click();
    await page.locator('#navStart').click();
    await page.locator('[data-screen="pick-place"]').click();
    await held.check();
    await page.waitForFunction(() => !document.querySelector('#rackHandoffStart').disabled);
    await start.click();
    await page.waitForFunction(() => document.querySelector('#rackHandoffState').textContent.includes('회전'));
    assert.equal(goals.length,1);
    assert(Math.hypot(goals[0].x-home.x,goals[0].y-home.y)<1e-8);
    assert(Math.abs(goals[0].yaw)<1e-8);
    status.pose.map={...home,yaw:0};
    status.navigation.state='succeeded';
    await page.waitForFunction(() => document.querySelector('#rackHandoffState').textContent.includes('전진'));
    assert.equal(goals.length,2);
    assert(goals[1].x>0.1);
    status.pose.map = goals[1];
    status.navigation.state='succeeded';
    await page.waitForFunction(() => document.querySelector('#rackHandoffState').textContent.includes('운행 완료'));
    assert(await start.isDisabled(), 'completed handoff must consume confirmations');
    assert.deepEqual(errors,[]);
    assert.deepEqual(posts.filter(p=>p.startsWith('/api/pick-motion')),['/api/pick-motion/start','/api/pick-motion/confirm']);
    assert(posts.includes('/api/process/stop'));
    assert(posts.includes('/api/control/acquire'));
    assert(subscriptions.some(channels=>Array.isArray(channels)&&channels.includes('arm')
      &&channels.includes('camera/wrist')&&!channels.includes('camera/front')));
    console.log('PASS: control center runs picking, pallet confirmation, navigation preparation, turn and rack approach');
  } finally {
    for (const timer of timers) clearInterval(timer);
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode=1; });
