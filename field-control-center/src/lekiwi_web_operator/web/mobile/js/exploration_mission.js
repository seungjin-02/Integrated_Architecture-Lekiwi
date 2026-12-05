import {Mission} from './mission.js?v=rack-precision-1';
// Native Explorer supplies obstacle-aware map building. Mobile adds bounded return workflow.
export class ExplorationMission extends Mission {
 get busy(){return super.busy||['exploring','saving_map','stopping_mapping','starting_navigation','localizing'].includes(this.state);}
 get canReturn(){return this.state==='exploring'||super.canReturn;}
 async start(options,status){
  if(options.mode!=='explore')return super.start(options,status);
  if(this.busy)throw Error('현재 운행을 먼저 종료하세요');
  if(!this.validPose(status?.pose?.map))throw Error('출발점 지도 위치가 필요합니다');
  if(!['running','external'].includes(status?.processes?.mapping?.state))throw Error('지도 탭에서 지도 생성을 먼저 시작하세요');
  if(!Number.isFinite(options.seconds)||options.seconds<60||options.seconds>3600||!Number.isFinite(options.radius)||options.radius<1||options.radius>10)throw Error('운행 범위와 시간을 확인하세요');
  this.adjustment=null;this.epoch++;const epoch=this.epoch;this.origin={...status.pose.map};this.home={...this.origin};this.returnPose=null;this.deadline=this.clock()+options.seconds;this.radius=options.radius;this.state='exploring';this.reason='새 공간 탐색 중';
  const r=await this.post('/api/explore/start',{});if(epoch!==this.epoch)return;
  if(!r?.ok){this.state='failed';this.reason=r?.message??'탐색 시작 실패';}
 }
 async returnHome(){
  if(this.state==='exploring')return this.saveAndReturn();
  return super.returnHome();
 }
 async failPreparation(reason){
  this.invalidate(reason,'failed');
  await this.post('/api/process/stop',{name:'navigation'});
 }
 async saveAndReturn(){
  this.state='saving_map';this.reason='탐색 정지 후 복귀 지도 저장 중';this.stageAt=this.clock();this.saveSince=this.lastSaveSince;
  const epoch=this.epoch,r=await this.post('/api/explore/stop',{});if(epoch!==this.epoch)return;
  if(!r?.ok){this.state='failed';this.reason='탐색 정지 확인 실패';return;}
  const save=await this.post('/api/map/save',{});if(epoch!==this.epoch)return;
  if(!save?.ok){this.state='failed';this.reason=save?.message??'복귀 지도 저장 실패';}
 }
 async observe(status){
  this.lastSaveSince=status?.processes?.save_map?.since;
  if(this.state==='exploring'){
   const p=status?.pose?.map;
   if(!this.validPose(p)){await this.cancel('failed','지도 위치를 잃어 탐색을 종료했습니다');return;}
   const run=status.exploration;
   if(this.clock()>=this.deadline||Math.hypot(p.x-this.origin.x,p.y-this.origin.y)>=this.radius||['done','stopped'].includes(run?.state)){
    this.returnPose={...p};await this.saveAndReturn();
   }
   return;
  }
  if(this.state==='saving_map'){
   const save=status?.processes?.save_map;
   const isNew=Number.isFinite(save?.since)&&save.since!==this.saveSince;
   if(isNew&&save.state==='failed'){this.invalidate('지도를 저장하지 못해 복귀를 중단했습니다','failed');return;}
   if(isNew&&save.state==='succeeded'&&typeof save.map==='string'){
    if(this.validPose(status?.pose?.map))this.returnPose={...status.pose.map};
    if(!this.validPose(this.returnPose)){this.invalidate('복귀 시작 위치를 확인하지 못했습니다','failed');return;}
    const epoch=this.epoch;
    this.state='stopping_mapping';this.stageAt=this.clock();this.reason='지도 작성 종료 확인 중';
    this.savedMap=save.map.split('/').pop();
    const stop=await this.post('/api/process/stop',{name:'mapping'});if(epoch!==this.epoch)return;
    if(!stop?.ok)this.invalidate(stop?.message??'지도 작성 종료 실패','failed');
   }else if(this.clock()-this.stageAt>120){this.invalidate('지도 저장 확인 시간 초과','failed');}
   return;
  }
  if(this.state==='stopping_mapping'){
   const mapping=status?.processes?.mapping;
   if(mapping?.state==='failed'||this.clock()-this.stageAt>25){this.invalidate(mapping?.detail||'지도 작성 종료 확인 실패','failed');return;}
   if(mapping?.state!=='stopped')return;
   const epoch=this.epoch;
   this.state='starting_navigation';this.stageAt=this.clock();this.reason='생성한 지도에서 복귀 준비 중';
   const start=await this.post('/api/process/start',{name:'navigation',options:{map:this.savedMap}});
   if(epoch!==this.epoch)return;
   if(!start?.ok)this.invalidate(start?.message??'복귀 준비 실패','failed');
   return;
  }
  if(this.state==='starting_navigation'){
   const nav=status?.processes?.navigation;
   if(nav?.state==='failed'){this.invalidate(nav.detail||'복귀 주행 준비 실패','failed');return;}
   if(['running','external'].includes(nav?.state)&&nav.map===this.savedMap&&status?.navigation?.state!=='unavailable'){
    const epoch=this.epoch;this.state='localizing';this.stageAt=this.clock();
    const r=await this.postWhenNavReady('/api/nav/initial_pose',this.returnPose,epoch);if(epoch!==this.epoch)return;
    if(!r?.ok)await this.failPreparation(r?.message??'복귀 위치 초기화 실패');
   }else if(this.clock()-this.stageAt>60)await this.failPreparation('복귀 준비 시간 초과');
   return;
  }
  if(this.state==='localizing'){
   const nav=status?.processes?.navigation;
   if(nav?.state==='failed'||nav?.state==='stopped'||status?.mode==='navigation_blocked'){
    this.invalidate(nav.detail||'복귀 주행 안전 감독이 종료됐습니다','failed');return;
   }
   if(status?.navigation?.is_localized&&this.validPose(status?.pose?.map)&&status?.motor?.ready===true){
    this.queue=[{...this.origin,isHome:true}];this.reason='출발점 복귀 중';await this.next();
   }else if(this.clock()-this.stageAt>30)await this.failPreparation('복귀 위치 확인 시간 초과');
   return;
  }
  return super.observe(status);
 }
 async cancel(state='stopped',reason='운행 종료'){
  if(['stopping_mapping','starting_navigation','localizing'].includes(this.state)){
   const stopNav=this.state!=='stopping_mapping';
   this.invalidate(reason,state);
   if(stopNav){
    const epoch=this.epoch,r=await this.post('/api/process/stop',{name:'navigation'});
    if(epoch===this.epoch&&!r?.ok)this.invalidate(r?.message??'복귀 주행 종료 요청 실패','failed');
   }
   return;
  }
  if(['exploring','saving_map'].includes(this.state)){
   const epoch=++this.epoch;this.state='canceling';const r=await this.post('/api/explore/stop',{});if(epoch!==this.epoch)return;
   this.state=r?.ok?state:'failed';this.reason=r?.ok?reason:'탐색 정지 확인 실패';return;
  }
  return super.cancel(state,reason);
 }
}
