(() => {
  const client = crypto.randomUUID();
  const transitions = new Map([['starting',[2000,'picking']], ['lifting',[2400,'ready']]]);
  let owner = false, phase = 'idle', run = '', request = '', since = performance.now();
  const levels = [[.08,.45],[.16,.8]];
  const stopped = () => ({state:'stopped'});
  const modes = {bringup:{state:'running'}, navigation:stopped(), mapping:stopped(), save_map:stopped()};
  const mapInfo = {width:128,height:80,resolution:.05,origin:{x:-3.2,y:-2,yaw:0}};
  let mapCount = 1, sequence = 0, poseSequence = 0, power = false, motion = null, nextGoal = null;
  let pose = {x:0,y:0,yaw:0}, nav = {is_localized:false,state:'idle'};
  const library = {'demo-room.yaml':{label:'데모 실습 공간',route:[]}};
  const mapCanvas = document.createElement('canvas');
  mapCanvas.width=mapInfo.width;mapCanvas.height=mapInfo.height;
  const grid = mapCanvas.getContext('2d');
  grid.fillStyle='#cdcdcd';grid.fillRect(0,0,128,80);
  grid.fillStyle='#191919';grid.fillRect(8,8,112,64);
  grid.fillStyle='#fefefe';grid.fillRect(10,10,108,60);
  grid.fillStyle='#191919';grid.fillRect(102,29,6,13);grid.fillRect(14,56,14,6);
  window.demoMapImage=mapCanvas.toDataURL();
  const frames = document.createElement('canvas');frames.width=440;frames.height=230;
  const view=frames.getContext('2d');
  function cameraFrame() {
    view.fillStyle='#142631';view.fillRect(0,0,440,230);
    view.fillStyle='#91b6b0';view.fillRect(65,156,310,12);
    view.fillStyle='#a4cfbd';view.fillRect(84,148,28,8);view.fillRect(326,148,28,8);
    view.fillStyle='#efc378';
    const raised=phase==='ready'||phase==='lifting';
    const onPallet=phase==='picking'||raised;
    view.fillRect(onPallet?221:105,raised?84:111,42,37);
    if(raised){view.fillStyle='#91b6b0';view.fillRect(181,121,136,9);}
    view.fillStyle='#e5f3ed';view.font='600 15px sans-serif';view.fillText('가상 카메라',16,25);
    view.fillStyle='#b8d9ce';view.font='14px sans-serif';view.fillText('상자와 팔레트 위치 시연',16,212);
    return Uint8Array.from(atob(frames.toDataURL('image/jpeg',.8).split(',')[1]),ch=>ch.charCodeAt(0));
  }
  const makeMap = name => ({name,modified:Math.floor(Date.now()/1000),width:128,height:80,resolution:.05,origin:[-3.2,-2,0]});
  const maps = [makeMap('demo-room.yaml')];
  window.demoExportMap = name => {
    const encode = value => new TextEncoder().encode(value);
    const stem = name.replace(/\.yaml$/, '');
    const pgmHeader = encode('P5\n128 80\n255\n');
    const pixels = grid.getImageData(0,0,128,80).data.filter((_,index)=>index%4===0);
    const pgm = new Uint8Array(pgmHeader.length+pixels.length);
    pgm.set(pgmHeader);pgm.set(pixels,pgmHeader.length);
    const files = [
      [name,encode(`image: ${stem}.pgm\nresolution: 0.05\norigin: [-3.2, -2, 0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n`)],
      [stem+'.pgm',pgm],
      ['route.json',encode(JSON.stringify(library[name],null,2))],
    ];
    const chunks=[], directory=[];
    let offset=0, size=0;
    const header = (length,signature) => {
      const bytes=new Uint8Array(length), view=new DataView(bytes.buffer);
      view.setUint32(0,signature,true);
      return {bytes,view};
    };
    for(const [filename,data] of files){
      const path=encode(filename);
      let crc=0xffffffff;
      for(const byte of data){
        crc^=byte;
        for(let bit=0;bit<8;bit++)crc=(crc>>>1)^((crc&1)?0xedb88320:0);
      }
      crc=(crc^0xffffffff)>>>0;
      const local=header(30,0x04034b50), central=header(46,0x02014b50);
      local.view.setUint16(4,20,true);central.view.setUint16(4,20,true);central.view.setUint16(6,20,true);
      for (const [entry,start] of [[local,14],[central,16]]){
        entry.view.setUint32(start,crc,true);
        entry.view.setUint32(start+4,data.length,true);
        entry.view.setUint32(start+8,data.length,true);
        entry.view.setUint16(start+12,path.length,true);
      }
      central.view.setUint32(42,offset,true);
      chunks.push(local.bytes,path,data);directory.push(central.bytes,path);
      offset+=local.bytes.length+path.length+data.length;size+=central.bytes.length+path.length;
    }
    const end=header(22,0x06054b50);
    end.view.setUint16(8,files.length,true);end.view.setUint16(10,files.length,true);
    end.view.setUint32(12,size,true);end.view.setUint32(16,offset,true);
    const url=URL.createObjectURL(new Blob([...chunks,...directory,end.bytes],{type:'application/zip'}));
    setTimeout(()=>URL.revokeObjectURL(url),30000);
    return url;
  };
  function move(x,y,yaw=.0){
    pose={x:Math.max(-2.5,Math.min(2.5,x)),y:Math.max(-1.4,Math.min(1.4,y)),yaw};
  }
  function tick() {
    const now=performance.now();
    if(nextGoal){
      const t=Math.min(1,(now-nextGoal.at)/nextGoal.duration);
      const {from,to}=nextGoal;
      move(from.x+(to.x-from.x)*t,from.y+(to.y-from.y)*t,from.yaw+(to.yaw-from.yaw)*t);
      if(t===1){nextGoal=null;nav={...nav,state:'succeeded'};}
    }else if(power&&owner&&motion&&now-motion.at<350&&modes.navigation.state!=='running'){
      const {x,y,yaw}=motion;
      move(pose.x+(x*Math.cos(pose.yaw)-y*Math.sin(pose.yaw))*.045,
           pose.y+(x*Math.sin(pose.yaw)+y*Math.cos(pose.yaw))*.045,pose.yaw+yaw*.075);
    }
  }
  function setPhase(next) { phase = next; since = performance.now(); }
  function job() {
    const transition = transitions.get(phase);
    if (transition && performance.now() - since >= transition[0]) setPhase(transition[1]);
    const messages = {starting:'가상 로봇이 상자를 집어 팔레트에 놓는 중입니다.', stopped:'팔 작업을 정지했습니다.'};
    return {ok:true, phase, run_id:run, request_id:request, message:messages[phase] || '',
      ...(phase === 'ready' ? {robot_id:'sample-arm',pose_verified:true,local_client_disconnected:true} : {})};
  }
  function snapshot() {
    return {
      mode:modes.navigation.state==='running'?'navigation':'idle',estop:{is_latched:false},motor:{ready:power},processes:modes,
      pose:{map:{...pose},odom:{...pose}},odom:{...pose,vx:0,vy:0,wz:0},ages:{scan:0,odom:0,motor_states:0},
      teleop:{is_allowed:owner&&power,pads:{drive:{levels},mapping:{levels}}},navigation:nav,ros:{domain_id:0},
      zmq_host:{session:transitions.has(phase)||phase==='picking'?'active':'idle',age:0},
      teleop_arm:{is_follower_present:true,follower_age:0,is_session_active:false,
        leader:{is_relaying:false},follower:{robot_id:'sample-arm',state:'idle'}},
      motors:Array.from({length:9},(_,i)=>({id:i+1,online:true,torque_enabled:i>=6?power:phase==='ready'})),
      control:{holder:owner?{client_id:client}:null}
    };
  }
  class DemoSocket {
    static OPEN = 1;
    readyState = 0;
    channels = [];
    constructor() {
      this.start = setTimeout(()=>{
        this.readyState = 1;
        const publish = () => {
          tick();
          this.emit({type:'status',status:snapshot()});
          if(modes.mapping.state==='running'){
            this.emit({type:'map',seq:++sequence,info:mapInfo,png:window.demoMapImage.split(',')[1]});
          }
          if(nextGoal)this.emit({type:'plan',points:[nextGoal.from,nextGoal.to]});
          const cameras = ['camera/top','camera/left_wrist','camera/right_wrist'];
          for(const [id,channel] of cameras.entries()){
            if(!this.channels.includes(channel))continue;
            const image=cameraFrame(), frame=new Uint8Array(image.length+1);
            frame[0]=id+1;frame.set(image,1);this.onmessage?.({data:frame.buffer});
          }
        };
        this.emit({type:'welcome',client_id:client});
        publish();
        this.timer = setInterval(publish, 200);
      },50);
    }
    emit(value) { this.onmessage?.({data:JSON.stringify(value)}); }
    send(message) {
      const data = JSON.parse(message);
      if(data.type==='subscribe')this.channels=data.channels;
      if(data.type==='teleop')motion={...data,at:performance.now()};
    }
    close() { clearTimeout(this.start); clearInterval(this.timer); this.readyState=3; this.onclose?.(); }
  }
  window.WebSocket = DemoSocket;
  window.fetch = async (url, options = {}) => {
    const path = new URL(url,'https://preview.test').pathname;
    const body = options.body ? JSON.parse(options.body) : {};
    const response = (data,status=200) => Response.json(data,{status});
    const ok = () => response({ok:true});
    if (options.method !== 'POST') {
      const reads = {
        '/api/info':{pick_motion_robot_id:'sample-arm',features:{has_navigation:true,has_motor_msgs:true},is_read_only:false},
        '/api/status':snapshot(),
        '/api/mobile/diagnostics':{devices:{lekiwi_motor:true,ydlidar:true}},
        '/api/library':{maps:library,map_management:true},
        '/api/maps':{maps},
        '/api/mobile/operations':{enabled:false,running:false,last_observed_at:null,recent:[],dropped:0,write_failures:0,error:null},
        '/api/pick-motion/status':job(),
      };
      return path in reads ? response(reads[path]) : response({ok:false},404);
    }
    if (path === '/api/control/acquire') {owner=true;return ok();}
    if (path === '/api/control/release') {owner=false;return ok();}
    if (path === '/api/estop') {setPhase('stopped');owner=false;return ok();}
    if (path === '/api/motor/power') {power=body.enabled===true;return ok();}
    if (path === '/api/process/start' && ['bringup','mapping','navigation'].includes(body.name)) {
      modes[body.name]={state:'running',since:Date.now()/1000,pid:1};
      if(body.name==='navigation'){
        modes.navigation.map=body.options?.map;
        nav={is_localized:true,state:'idle'};
        power=true;
      }
      return ok();
    }
    if (path === '/api/process/stop' && Object.hasOwn(modes,body.name)){
      modes[body.name]=stopped();
      if(body.name==='navigation'){nextGoal=null;nav={is_localized:false,state:'idle'};power=false;}
      return ok();
    }
    if (path === '/api/map/save' && modes.mapping.state==='running'){
      modes.save_map={state:'running',since:Date.now()/1000};
      setTimeout(()=>{
        const name=`demo-slam-${mapCount++}.yaml`;
        for(const map of maps)map.is_last=false;
        maps.push({...makeMap(name),is_last:true});
        library[name]={label:`시연 지도 ${mapCount-1}`,route:[]};
        modes.save_map={state:'succeeded',map:name,since:Date.now()/1000};
      },650);
      return ok();
    }
    if (['/api/library/route','/api/library/rename','/api/library/delete'].includes(path) && Object.hasOwn(library,body.name)){
      if(path.endsWith('/delete')){maps.splice(maps.findIndex(map=>map.name===body.name),1);delete library[body.name];return ok();}
      const map=library[body.name];
      map.label=body.label;
      if(Array.isArray(body.route))map.route=body.route;
      return response({ok:true,map});
    }
    if (path === '/api/nav/initial_pose'){
      move(body.x,body.y,body.yaw);
      const initial_pose_seq=++poseSequence;
      nav={...nav,is_localized:true,initial_pose_seq,initial_pose_status:'confirmed'};
      return response({ok:true,initial_pose_seq});
    }
    if (path === '/api/nav/preview' && Array.isArray(body.points)){
      const points=[pose,...body.points];
      const legs=points.slice(1).map((point,i)=>[points[i],point]);
      return response({ok:true,map:modes.navigation.map,path:points,legs,center_margins:legs.map(()=>.40)});
    }
    if (path === '/api/nav/goal' && modes.navigation.state==='running'){
      const goal_id=crypto.randomUUID();
      const to={x:body.x,y:body.y,yaw:body.yaw};
      nextGoal={from:{...pose},to,at:performance.now(),duration:1400};
      nav={...nav,goal_id,state:'active'};
      return response({ok:true,goal_id});
    }
    if (path === '/api/nav/cancel'){nextGoal=null;nav={...nav,state:'canceled'};return ok();}
    if (['/api/nav/speed','/api/explore/stop'].includes(path)) return ok();
    if (path === '/api/pick-motion/start' && owner && ['idle','stopped'].includes(phase) && body.confirm === true) {
      run=crypto.randomUUID();request=body.request_id;setPhase('starting');return response(job());
    }
    if (path === '/api/pick-motion/confirm' && run && body.run_id === run && phase === 'picking' && body.confirm === true) {
      setPhase('lifting');return response(job());
    }
    if (path === '/api/pick-motion/stop' && run && (body.run_id === run || body.request_id === request)) {
      setPhase('stopped');return response(job());
    }
    return response({ok:false,message:'현재 가상 작업 상태에서는 이 요청을 실행할 수 없습니다.'},409);
  };
})();

document.getElementById('rackTraining').hidden = false;
