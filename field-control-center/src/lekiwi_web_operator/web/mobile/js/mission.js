// Supervised mission sequencing. No ROS/driver ownership; native Nav2 remains authoritative.
export class Mission {
 constructor(post,clock=()=>performance.now()/1000){this.post=post;this.clock=clock;this.state='idle';this.epoch=0;this.reason='대기';}
 get busy(){return ['sending','await_goal','running','turning','returning','canceling','await_stop','await_return'].includes(this.state);}
 get canReturn(){return this.state==='running';}
 get summary(){return this.adjustment?[this.adjustment,this.reason].join(' · '):this.reason;}
 validPose(p){return p&&['x','y','yaw'].every(k=>Number.isFinite(p[k]));}
 navigationFailure(status){
  const process=status?.processes?.navigation;
  if(process?.state==='failed')return process.detail||'주행 준비가 실패했습니다';
  if(status?.mode==='navigation_blocked'||status?.motor?.ready!==true)return '주행 안전 감독 또는 바퀴 준비 상태를 확인할 수 없습니다';
  if(!['running','external'].includes(process?.state))return '지도 주행이 종료되었습니다';
  if(status?.navigation?.is_localized!==true||!this.validPose(status?.pose?.map))return '지도 위 로봇 위치를 확인할 수 없습니다';
  return null;
 }
 async start({mode,points,cycles=1,seconds=300,validatedRoute=false,rackReference=null},status){
  if(this.busy)throw Error('현재 운행을 먼저 종료하세요');
  if(!['goal','roundtrip','route','rack'].includes(mode))throw Error('지원하지 않는 운행 방식');
  if(!this.validPose(status?.pose?.map))throw Error('출발점의 지도 위치를 확인할 수 없습니다');
  if(!Number.isInteger(cycles)||cycles<1||cycles>20||!Number.isFinite(seconds)||seconds<60||seconds>3600)throw Error('운행 조건이 올바르지 않습니다');
  if(!Array.isArray(points)||!points.length||points.length>100||!points.every(p=>this.validPose(p)))throw Error('목표를 선택하세요');
  if(mode==='roundtrip'&&!validatedRoute&&points.length!==1)throw Error('왕복 목표는 한 곳을 선택하세요');
  const failure=this.navigationFailure(status);
  if(failure||status?.motor?.ready!==true)throw Error(failure||'바퀴 준비 상태를 확인하세요');
  if(mode==='rack'&&(!rackReference||
   rackReference.reference!=='lidar_origin'||rackReference.distanceCm!==35||!this.validPose(rackReference.face)
   ||!rackReference.lidarOffset||!['x','y'].every(k=>Number.isFinite(rackReference.lidarOffset[k]))
   ||Object.hasOwn(rackReference,'envelopeCm')||Object.hasOwn(rackReference,'gap')))
   throw Error('LiDAR 원점 기준 35cm 랙 목표를 다시 선택하세요');
  if(mode==='rack'&&rackReference){
   const {face,lidarOffset}=rackReference,goal=points.at(-1),c=Math.cos(face.yaw),s=Math.sin(face.yaw);
   const x=face.x-.35*c-(c*lidarOffset.x-s*lidarOffset.y);
   const y=face.y-.35*s-(s*lidarOffset.x+c*lidarOffset.y);
   const yawError=Math.abs(Math.atan2(Math.sin(goal.yaw-face.yaw),Math.cos(goal.yaw-face.yaw)));
   if(Math.hypot(goal.x-x,goal.y-y)>.001||yawError>1e-6)
    throw Error('랙 목표가 LiDAR 원점 기준 35cm와 다릅니다. 목표를 다시 확인하세요');
  }
  this.home={...status.pose.map};this.mode=mode;this.queue=[];this.epoch++;this.pending=null;this.adjustment=null;
  this.validatedRoute=validatedRoute;this.visited=[];
  this.rackReference=rackReference;
  for(let i=0;i<(mode==='route'?cycles:1);i++)this.queue.push(...points.map(p=>({...p})));
  if(mode==='rack'){
   const yaw=Math.atan2(-Math.sin(this.home.yaw),-Math.cos(this.home.yaw));
   this.queue.unshift({...this.home,yaw,isTurn:true});
  }
  if(mode==='route')this.queue.push({...this.home,isHome:true});
  if(mode==='roundtrip'){
   const target=this.queue.at(-1);
   if(Math.hypot(target.x-this.home.x,target.y-this.home.y)<.10)throw Error('출발점에서 10cm 이상 떨어진 왕복 목표를 선택하세요');
   if(!validatedRoute)target.yaw=Math.atan2(target.y-this.home.y,target.x-this.home.x);
  }
  this.deadline=this.clock()+seconds;await this.next();
 }
 queueRoundtripHome(pose){
  if(Math.hypot(pose.x-this.home.x,pose.y-this.home.y)<=.05){this.queue=[];return;}
  const stops=[...this.visited.slice().reverse(),this.home];
  const yaw=Math.atan2(stops[0].y-pose.y,stops[0].x-pose.x);
  const delta=pose.yaw-yaw;
  const turn=Math.abs(Math.atan2(Math.sin(delta),Math.cos(delta)))>.20
   ? [{x:pose.x,y:pose.y,yaw,isHome:true,isTurn:true}] : [];
  this.queue=[...turn,...stops.map((p,i)=>{
   const previous=i?stops[i-1]:pose;
   return {...p,yaw:Math.atan2(p.y-previous.y,p.x-previous.x),isHome:true};
  })];
 }
 async next(){
  if(!this.queue.length){this.state='complete';this.reason='운행 완료';return;}
  const epoch=this.epoch;this.pending=this.queue.shift();this.goalId=null;this.sentAt=this.clock();this.state='sending';
  this.reason=this.pending.isTurn?(this.mode==='rack'?'랙 접근 전 180° 회전 요청 중':'복귀 방향 회전 요청 중'):'목표 요청 중';
  const {x,y,yaw}=this.pending;const body={x,y,yaw};
  if(this.mode==='roundtrip'&&!this.pending.isHome&&!this.validatedRoute)body.roundtrip_outbound=true;
  const result=await this.postWhenNavReady('/api/nav/goal',body,epoch);
  if(epoch!==this.epoch)return;
  if(!result?.ok||typeof result.goal_id!=='string'){this.state='failed';this.reason=result?.ok?'목표 식별자를 받지 못했습니다':result?.message??'목표 전송 실패';return;}
  if(body.roundtrip_outbound&&this.validPose(result.adjusted_goal)){
   this.pending={...this.pending,...result.adjusted_goal};
   this.adjustment=result.message;
  }
  this.goalId=result.goal_id;
  this.state='await_goal';this.reason='목표 실행 확인 대기';
 }
 async postWhenNavReady(path,body,epoch){
  for(let attempt=0;attempt<20;attempt++){
   if(epoch!==this.epoch)return null;
   const result=await this.post(path,body,true);
   if(result?.retryable!==true||attempt===19)return result;
   this.reason=result.message;
   await new Promise(resolve=>setTimeout(resolve,500));
  }
 }
 async update(status){
  if(!['await_goal','running','turning','returning'].includes(this.state))return;
  const nav=status?.navigation,pose=status?.pose?.map;
  if(this.goalId&&nav?.goal_id===this.goalId&&['failed','canceled','aborted','rejected'].includes(nav.state)){
   this.invalidate(nav.message||'목표 이동이 중단되었습니다. 지도에서 현재 위치와 통로를 확인하세요.','failed');
   return;
  }
  const finalGoal=!this.queue.length&&!this.pending.isTurn&&(this.mode!=='roundtrip'||this.pending.isHome);
  if(finalGoal&&this.mode==='rack'&&this.goalId&&nav?.goal_id===this.goalId&&nav.state==='succeeded'&&this.validPose(pose)){
   const delta=pose.yaw-this.pending.yaw;
   const degrees=Math.abs(Math.atan2(Math.sin(delta),Math.cos(delta)))*180/Math.PI;
   if(degrees>5){
    this.invalidate(`랙 도착 방향 오차 ${degrees.toFixed(1)}° · 5° 기준 초과. 정렬을 확인하세요.`,'failed');
    return;
   }
  }
  if(finalGoal&&this.goalId&&nav?.goal_id===this.goalId&&nav.state==='succeeded'
   &&this.validPose(pose)&&Math.hypot(pose.x-this.pending.x,pose.y-this.pending.y)<=(this.mode==='rack'?.06:.25)){
   await this.next();
   if(this.mode==='rack'&&this.rackReference){
    const {face,lidarOffset}=this.rackReference;
    const distance=(p)=>{
     const c=Math.cos(p.yaw),s=Math.sin(p.yaw);
     const x=p.x+c*lidarOffset.x-s*lidarOffset.y,y=p.y+s*lidarOffset.x+c*lidarOffset.y;
     return Math.round(100*((face.x-x)*Math.cos(face.yaw)+(face.y-y)*Math.sin(face.yaw)));
    };
    this.reason=`운행 완료 · LiDAR 원점↔랙 앞면 목표 35cm / 지도상 정지 추정 ${distance(pose)}cm`;
   }
   return;
  }
  const failure=this.navigationFailure(status);
  if(failure){
   if(['running','external'].includes(status?.processes?.navigation?.state))await this.cancel('failed',failure);
   else this.invalidate(failure,'failed');
   return;
  }
  if(this.clock()>this.sentAt+(this.pending.isTurn?52:120)){await this.cancel('failed','목표 도달 시간 초과');return;}
  if(this.clock()>this.deadline&&!this.pending.isHome){
   if(this.canReturn)await this.returnHome();
   else await this.cancel('failed','운행 시간 안에 목표 실행을 확인하지 못했습니다');
   return;
  }
  if(nav?.goal_id!==this.goalId)return;
  const distance=Math.hypot(pose.x-this.pending.x,pose.y-this.pending.y);
  if(this.pending.isTurn&&distance>(this.mode==='rack'?.06:.12)){await this.cancel('failed','제자리 회전 중 위치가 벗어나 운행을 중단했습니다');return;}
  if(nav.state==='active'){
   if(['roundtrip','rack'].includes(this.mode)&&!this.pending.isTurn&&Number.isFinite(status.odom?.vx)&&status.odom.vx<-.025){
    await this.cancel('failed','후진이 감지되어 운행을 중단했습니다');return;
   }
   this.state=this.pending.isTurn?'turning':this.pending.isHome?'returning':'running';
   this.reason=this.pending.isTurn?(this.mode==='rack'?'랙 접근 전 180° 제자리 회전 중':'출발점을 향해 제자리 회전 중'):this.pending.isHome?(this.mode==='roundtrip'?'출발점으로 전진 복귀 중':'출발점 복귀 중'):(this.mode==='rack'?'랙 앞까지 전진 중':'운행 중');
   return;
  }
  if(nav?.state==='succeeded'){
   if(distance>(this.mode==='rack'?.06:.25)){await this.cancel('failed','도착 위치 불일치');return;}
   if(this.pending.isTurn){
    const delta=pose.yaw-this.pending.yaw;
    if(Math.abs(Math.atan2(Math.sin(delta),Math.cos(delta)))>.25){await this.cancel('failed','회전 후 방향을 확인하지 못해 정지했습니다');return;}
   }else if(this.mode==='roundtrip'&&!this.pending.isHome){
    if(this.queue.length)this.visited.push({...this.pending});
    else this.queueRoundtripHome(pose);
   }
   await this.next();
  }
 }
 async cancel(state='stopped',reason='운행 종료'){
  if(['canceling','await_stop'].includes(this.state))return;
  const epoch=++this.epoch;this.state='canceling';this.queue=[];
  const result=await this.post('/api/nav/cancel',{});
  if(epoch!==this.epoch)return;
  if(!result?.ok){this.invalidate('정지 요청을 확인하지 못했습니다','failed');return;}
  this.state='await_stop';this.reason='목표 취소 확인 중';this.cancelAt=this.clock();
  this.afterStop={state,reason};
 }
 async returnHome(){
  if(!this.home||!this.canReturn||!this.goalId)throw Error('운행이 시작된 뒤에 복귀할 수 있습니다');
  const epoch=++this.epoch;this.state='canceling';this.queue=[];
  const result=await this.post('/api/nav/cancel',{});
  if(epoch!==this.epoch)return;
  if(!result?.ok){this.state='failed';this.reason='복귀 전 취소 요청 실패';return;}
  // Wait for a terminal cancellation status before issuing the return goal.
  this.state='await_return';this.reason='현재 목표 취소 확인 중';this.cancelAt=this.clock();
 }
 async observe(status){
  if(['await_return','await_stop'].includes(this.state)){
   const returning=this.state==='await_return', nav=status?.navigation;
   const navStopped=['stopped','failed'].includes(status?.processes?.navigation?.state);
   const terminal=!!this.goalId&&nav?.goal_id===this.goalId
    &&['canceled','succeeded','failed','aborted','rejected'].includes(nav.state);
   if(returning){
    const failure=this.navigationFailure(status);
    if(failure){this.invalidate(failure,'failed');return;}
    if(terminal){
     if(this.mode==='roundtrip')this.queueRoundtripHome(status.pose.map);
     else this.queue=[{...this.home,isHome:true}];
     await this.next();return;
    }
   }else if(navStopped||terminal){
    this.invalidate(this.afterStop.reason,this.afterStop.state);return;
   }
   if(this.clock()-this.cancelAt>5)this.invalidate('취소 확인 시간 초과 · 지도 주행 종료 상태를 확인하세요','failed');
   return;
  }
  await this.update(status);
 }
 invalidate(reason,state='stopped'){this.epoch++;this.queue=[];this.pending=null;this.goalId=null;this.state=state;this.reason=reason;}
 disconnected(){if(this.state!=='failed'&&this.state!=='complete')this.invalidate('연결 끊김 · 새 조작을 기다리는 중');}
}
