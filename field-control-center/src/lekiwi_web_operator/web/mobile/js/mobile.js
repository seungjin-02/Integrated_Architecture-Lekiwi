import {ExplorationMission} from './exploration_mission.js?v=fixed-lidar35-1';
import {Connection} from './native/connection.js?v=fixed-lidar35-1';
import {connectOperations} from './field_operations.js';
import {createMapView} from './native/widgets/map_view.js?v=fixed-lidar35-1';
import {mountRackAlignmentPreview} from './rack_alignment_preview.js?v=fixed-lidar35-1';
import {RACK_LIDAR_REFERENCE,RACK_LIDAR_DISTANCE_CM,rackTargetFromLidar,lidarRackDistanceCm} from './rack_approach_geometry.js?v=fixed-lidar35-1';
const aliases={main:'panel',link:'badge',notice:'message',cameraRole:'cameraSelect',driveCamera:'camera',cameraState:'cameraError',readiness:'state',speedLabel:'speedValue',speedSource:'limitNote',zero:'stop'};
const $=id=>document.getElementById(aliases[id]??id),tell=m=>{$('notice').textContent=m??'';};
let arming=false,startGeneration=0,directionKey=null,cameraEnabled=true;
let mappingPaused=false,lastSavedMap=null,lastMapAt=0,mappingRun=null,mappingSequence=null;
let liveMap=null,savedMaps=[],savedGrid=null,mapListRequest=0,navOverlayKey=null,savingRequest=false,mapEditing=false,navRequested=false;
let navStopRequest=null,openingSavedMap=false,pendingMissionStart=null;
let rackHandoffApproach=null,rackHandoffStarting=false,rackHandoffRun=false,rackHandoffMessage='';
let pickMotionRun=null,pickMotionCommand=null,pickMotionStopping=null,pickMotionPolling=false,pickMotionMessage='';
const DIR={forward:[1,0,0],back:[-1,0,0],left:[0,1,0],right:[0,-1,0],turn_left:[0,0,1],turn_right:[0,0,-1]};

// Scale pad input continuously within the speed levels allowed by the engine.
function padLevels(pad){return status?.teleop?.pads?.[pad]?.levels??[];}
function nativeLevel(pad='drive'){return Math.max(0,padLevels(pad).length-1);}
function speedScale(pad='drive'){
 const value=Math.max(1,Math.min(20,Number($('speed').value)||1));
 const levels=padLevels(pad),top=levels.at(-1)?.[0],first=levels[0]?.[0];
 const minimum=Number.isFinite(top)&&top>0&&Number.isFinite(first)&&first>0?Math.min(1/3,first/top):1/3;
 return minimum+((value-1)/19)*(1-minimum);
}
const speedLabel=()=>({'1':'느리게','10':'보통','20':'빠르게'})[$('speed').value]??Math.round(speedScale()*100)+'%';
function setManualSpeed(value){
 $('speed').value=value;
 $('mappingSpeed').value=$('speed').value;
 render();
}
function pressed(){
 document.querySelectorAll('[data-dir],[data-map-dir]').forEach(button=>{
  const on=(tab==='maps'?button.dataset.mapDir:button.dataset.dir)===directionKey&&directionKey!==null;
  button.classList.toggle('pressed',on);
  button.setAttribute('aria-pressed',String(on));
 });
}
function toggleDirection(key){
 if(directionKey===key){stop();return;}
 directionKey=key;
 direction=DIR[key];
 pressed();
}
const conn=new Connection(tell);
let statusReceivedAt=0;
const freshStatus=()=>conn.isOpen&&status!==null&&Date.now()-statusReceivedAt<=3000;
const mission=new ExplorationMission((path,body,quiet)=>conn.post(path,body,quiet));let updatingMission=false;let route=[];let diagnostics=null,nativeInfo=null;let status=null,tab='drive',direction=null,target=null;
const updateOperations=connectOperations(conn,()=>tab==='system');
const processActive=name=>['running','external'].includes(status?.processes?.[name]?.state);
const canStopNavigation=()=>['starting','running','external'].includes(status?.processes?.navigation?.state);
const ownsControl=()=>conn.isOpen&&!!conn.clientId&&status?.control?.holder?.client_id===conn.clientId;
const canDrive=()=>freshStatus()&&ownsControl()&&!document.hidden&&!arming&&!rackHandoffStarting&&!pickMotionBlocksBase()&&!mission.busy&&status?.motor?.ready===true&&status?.teleop?.is_allowed===true&&status?.estop?.is_latched===false&&nativeInfo?.is_read_only!==true&&diagnostics?.devices?.lekiwi_motor===true;
const canMapDrive=()=>tab==='maps'&&canDrive()&&!mappingPaused&&processActive('mapping');
const canUsePad=()=>tab==='maps'?canMapDrive():tab==='drive'&&canDrive();
const mapping=createMapView($('mappingView'),null,{fitWithoutZoomIn:true,autoFitObserved:true,compactRobot:true,showTrail:false,zoomControls:true});
let pathVersion=0,pathChecking=false,pathAccepted=null,pathRejectedDraft=null,pathHistory=[],pathVias=[],addVia=false;
let initialRequest=null;
let pathMessage='목표를 선택하면 경로를 미리 계산합니다.';
const RACK_HINT='지도에서 랙 전면과 접근 방향을 지정하면 LiDAR 원점 기준 35cm 고정 목표를 확인합니다.';
// Verified commissioned navigation profile and active launch static TF. This
// configured frame offset is not a new physical calibration measurement.
const RACK_LIDAR_OFFSET=Object.freeze({x:0,y:0});
let rackPicking=false;
const navigation=createMapView($('navigationView'),onNavigationPose,{
 autoFitObserved:true,precisionPlacement:true,showTrail:false,onWaypointMove(index,pose){
  if(!canEditPath()||pathChecking||!pathVias[index])return;
  const vias=pathVias.slice();vias[index]=pose;previewPath(vias,target,{edit:true});
 },
});
function pathMode(){return ['goal','roundtrip','rack'].includes($('mission').value);}
function viaLimit(){return $('mission').value==='roundtrip'?4:9;}
function canEditPath(){return pathMode()&&ownsControl()&&navigationIsLocalized()&&!mission.busy&&!navStopRequest;}
function setPathDraft(vias,goal,path=null,margin=null){
 pathVias=vias;target=goal;navigation.setGoal(goal,margin);navigation.setWaypoints(vias);
 navigation.setPreview(path?.flatMap(p=>[p.x,p.y])??null);
 $('pathPoints').replaceChildren(...vias.map((point,index)=>{
  const row=document.createElement('li');
  row.append(`경유점 ${index+1} · ${point.x.toFixed(2)}, ${point.y.toFixed(2)} m `);
  for(const [action,label] of [['up','위로'],['down','아래로'],['remove','삭제']]){
   if((action==='up'&&index===0)||(action==='down'&&index===vias.length-1))continue;
   const button=document.createElement('button');
   button.type='button';button.textContent=label;button.dataset.viaAction=action;button.dataset.viaIndex=index;
   button.setAttribute('aria-label',`경유점 ${index+1} ${label}`);row.append(button);
  }
  return row;
 }));
}
function resetPath(){
 pathVersion++;pathChecking=false;pathAccepted=null;pathRejectedDraft=null;pathHistory=[];addVia=false;
 rackPicking=false;$('rackHint').textContent=RACK_HINT;
 $('rackLoaded').checked=false;
 pathMessage='목표를 선택하면 경로를 미리 계산합니다.';
 setPathDraft([],null);
}
function heading(from,to){return Math.atan2(to.y-from.y,to.x-from.x);}
function routeForPreview(vias,goal,home,mode){
 const outward=[...vias,goal].map((point,index,points)=>{
  const previous=index?points[index-1]:home;
  return {...point,yaw:index<points.length-1||mode==='roundtrip'?heading(previous,point):point.yaw};
 });
 if(mode!=='roundtrip')return {outward,points:outward};
 const returning=[...vias.slice().reverse(),home].map((point,index,points)=>({
  ...point,yaw:heading(index?points[index-1]:goal,point),
 }));
 return {outward,points:[...outward,...returning]};
}
async function previewPath(vias,goal,{edit=false,remember=edit,rackFace=goal===pathAccepted?.goal?pathAccepted?.rackFace:goal===pathRejectedDraft?.goal?pathRejectedDraft?.rackFace:null,execution=false}={}){
 if(!canEditPath()||!goal||pathChecking)return null;
 const version=++pathVersion,key=navigationOverlay(),mode=$('mission').value,old=pathAccepted;
 const home=status.pose.map;
 let {outward,points}=routeForPreview(vias,goal,home,mode);
 pathChecking=true;addVia=false;
 pathMessage='Nav2에서 경로를 확인하는 중입니다.';
 renderWorkflows();
 let result;
 try{
  if(rackFace){
   goal=rackTargetFromLidar(rackFace,RACK_LIDAR_OFFSET);
   ({outward,points}=routeForPreview(vias,goal,home,mode));
   result=await conn.post('/api/nav/preview',{points},true);
   if(result?.ok){
    const end=result.legs?.at(-1)?.at(-1);
    if(!end||Math.hypot(end.x-goal.x,end.y-goal.y)>.025)
     result={code:'conflict',message:'Nav2가 LiDAR 기준 35cm 고정 목표까지 경로를 만들지 못했습니다.'};
   }
  }else result=await conn.post('/api/nav/preview',{points},true);
 }
 catch{result=null;}
 if(version!==pathVersion)return null;
 pathChecking=false;
 if(key!==navigationOverlay()||!canEditPath()){
  resetPath();renderWorkflows();return null;
 }
 const stationaryTurn=Array.isArray(result?.path)&&result.path.length===1
  &&Math.hypot(goal.x-home.x,goal.y-home.y)<=.05
  &&Math.hypot(goal.x-result.path[0]?.x,goal.y-result.path[0]?.y)<=.05;
 if(result?.ok&&result.map===$('navigationMap').value&&Array.isArray(result.path)&&(result.path.length>=2||stationaryTurn)){
  if(remember&&old)pathHistory.push(old);
  pathRejectedDraft=null;
  const legs=Array.isArray(result.display_legs)?result.display_legs:Array.isArray(result.legs)?result.legs:null;
  const displayPath=legs?.length>=outward.length?legs.slice(0,outward.length).flat():result.path;
  const meters=displayPath.reduce((total,point,i)=>i
   ? total+Math.hypot(point.x-displayPath[i-1].x,point.y-displayPath[i-1].y):total,0);
  const margin=result.center_margins?.[outward.length-1];
  pathAccepted={vias,goal,path:displayPath,outward,rackFace,margin};
  if(rackFace){
   const distance=lidarRackDistanceCm(rackFace,goal,RACK_LIDAR_OFFSET);
   pathAccepted.rackDistanceMatched=Math.abs(distance-RACK_LIDAR_DISTANCE_CM)<.05;
   $('rackHint').textContent=`고정 목표 · 지도 기준 LiDAR 원점에서 랙 전면까지 약 ${Number(distance.toFixed(1))}cm`
    +(pathAccepted.rackDistanceMatched?'':' · 랙 표면과 접근 방향을 다시 지정하세요.');
  }
  setPathDraft(vias,goal,displayPath,margin);
  pathMessage=stationaryTurn?'제자리 방향 정렬 · 주행 가능':mode==='roundtrip'?`예상 가는 길 약 ${meters.toFixed(2)} m · 복귀 경로 확인 완료`:`예상 경로 약 ${meters.toFixed(2)} m · 주행 가능`;
  if(pathAccepted.rackDistanceMatched===false)pathMessage='LiDAR 기준 35cm 고정 목표가 아닙니다. 랙 표면을 다시 지정하세요.';
 }else{
  const reason=result?.message||'Nav2 경로를 확인할 수 없습니다.';
  if(execution){
   pathAccepted=null;
   pathRejectedDraft={goal,rackFace};
   setPathDraft(vias,goal,null,result?.restricted_center&&result.waypoint_index===outward.length-1?0:null);
   pathMessage=`운행 시작 전 경로 확인 실패 · ${reason}`;
   tell(pathMessage);
  }else{
   pathAccepted=old;
   if(old)setPathDraft(old.vias,old.goal,old.path,old.margin);
   else setPathDraft(vias,goal,null,result?.restricted_center&&result.waypoint_index===outward.length-1?0:null);
   pathMessage=old&&edit?`${reason} 이전 경로로 되돌렸습니다.`:reason;
  }
 }
 renderWorkflows();
 return result?.ok&&pathAccepted!==old?pathAccepted:null;
}
async function onNavigationPose(tool,pose){
 if(tool==='initial'){
  if(initialRequest||mission.busy||!ownsControl())return;
  clearNavigationTarget();
  navigation.setPlan(null);
  navigation.setScan(null);
  const request={};
  initialRequest=request;
  renderWorkflows();
  try{
   const result=await post('/api/nav/initial_pose',pose);
   if(initialRequest!==request)return;
   if(result?.ok&&Number.isInteger(result.initial_pose_seq)){
    request.seq=result.initial_pose_seq;
    request.timer=setTimeout(()=>{
     if(initialRequest===request){initialRequest=null;tell('초기 위치 반영을 확인하지 못했습니다. 다시 지정하세요.');renderWorkflows();}
    },10000);
   }else initialRequest=null;
  }catch{
   if(initialRequest===request){initialRequest=null;tell('초기 위치 요청 응답을 받지 못했습니다.');}
  }finally{renderWorkflows();}
  return;
 }
 if(tool!=='goal'||!navigationIsLocalized())return;
 if(pathMode()){
  if(!canEditPath()||pathChecking)return;
  if(!addVia)pathRejectedDraft=null;
  if($('mission').value==='rack'&&!addVia){
   rackPicking=false;
   pathAccepted=null;pathHistory=[];
   setPathDraft([],null);
   $('rackHint').textContent='LiDAR 원점에서 랙 전면까지 35cm인 고정 목표를 확인합니다.';
   previewPath([],pose,{rackFace:pose}).then(result=>{
    if(!result&&canEditPath())$('rackHint').textContent='LiDAR 기준 35cm 고정 목표에 주행할 수 없습니다. 경로 확인 이유를 확인하세요.';
   });
   return;
  }
  if(addVia&&target&&pathVias.length<viaLimit()){previewPath([...pathVias,pose],target,{edit:true});return;}
  $('rackHint').textContent=RACK_HINT;
  previewPath(pathVias,pose,{edit:!!target});
  return;
 }
 target=pose;
 navigation.setGoal(pose);
 renderWorkflows();
}
function clearNavigationTarget(){
 if(target||pathChecking||pathAccepted)resetPath();
}
function navigationIsLocalized(explore=$('mission').value==='explore'){
 return !!navigationOverlay()&&mission.validPose(status?.pose?.map)
  &&(explore||(!initialRequest&&!status?.navigation?.initial_pose_pending&&status?.navigation?.is_localized===true));
}
function updateInitialPose(){
 const nav=status?.navigation;
 if(!initialRequest?.seq||nav?.initial_pose_seq!==initialRequest.seq||!['confirmed','timeout'].includes(nav.initial_pose_status))return;
 clearTimeout(initialRequest.timer);
 initialRequest=null;
 tell(nav.initial_pose_status==='confirmed'?'새 초기 위치를 확인했습니다.':'초기 위치 반영을 확인하지 못했습니다. 다시 지정하세요.');
}
function setNavigationTools(enabled,localized){
 const goalButton=$('navigationView').querySelector('button[data-tool="goal"]');
 if(enabled&&!localized&&goalButton?.getAttribute('aria-pressed')==='true'){
  navigation.setToolsEnabled(false);
 }
 navigation.setToolsEnabled(enabled);
 if(goalButton)goalButton.disabled=!enabled||!localized;
}
function navigationOverlay(){
 const nav=status?.processes?.navigation;
 if($('mission').value==='explore')return liveMap&&mappingRun?'mapping:'+mappingRun:null;
 return processActive('navigation')&&nav?.map&&nav.map===$('navigationMap').value
  ? `navigation:${nav.map}:${nav.pid??''}:${nav.since??''}` : null;
}
function syncNavigationMap(){
 const explore=$('mission').value==='explore';
 navigation.setMap(explore?liveMap:savedGrid);
 const key=navigationOverlay();
 if(key===navOverlayKey)return;
 navOverlayKey=key;
 navigation.setRobot(null);
 navigation.setScan(null);
 navigation.setPlan(null);
 navigation.clearTrail();
}
function stop(){direction=null;directionKey=null;pressed();conn.send({type:'teleop',pad:tab==='maps'?'mapping':'drive',level:0,x:0,y:0,yaw:0});}
function post(path,data={}){stop();return conn.post(path,data);}
conn.connect();
function deviceLabel(value){return value===true?'인식됨':value===false?'설정 경로 확인 불가':'경로 미설정 · 미확인';}
function readinessText(devices,native,info,connected){
 if(!connected)return '로봇 연결을 확인하세요.';
 if(info?.is_read_only===true)return '현재 제어 엔진은 읽기 전용입니다. 센서·상태만 확인할 수 있습니다.';
 const reason=native?.teleop?.blocked_reason;if(typeof reason==='string'&&reason.trim())return reason;
 if(devices?.lekiwi_motor===false)return '설정한 모터 장치 경로를 확인할 수 없습니다.';
 if(devices?.lekiwi_motor!==true)return '모터 장치 경로가 확인되지 않았습니다.';
 return '로봇 제어 상태를 확인하세요.';
}
function markStep(id,index){[...$(id).children].forEach((step,i)=>{if(i===index)step.setAttribute('aria-current','step');else step.removeAttribute('aria-current');});}
const navLabels={
 pending:'목표 요청 중',accepted:'목표 수락',active:'목표로 이동 중',succeeded:'목표 도착',
 rejected:'목표 거절',aborted:'운행 실패',failed:'운행 실패',canceled:'목표 취소',
};
function setFieldText(id,text){
 const element=$(id);
 if(element.textContent!==text)element.textContent=text;
}
function renderFieldStatus(){
 const fresh=freshStatus();
 const connection=!conn.isOpen?(conn.linkState==='closed'?'연결 끊김':'연결 중'):!status?'상태 수신 대기':fresh?'연결됨':'상태 수신 지연';
 setFieldText('link',connection);
 const holder=status?.control?.holder;
 const owner=!fresh||!status.control||!Object.hasOwn(status.control,'holder')?'제어권 미확인':
  holder?(ownsControl()?'이 기기가 조종 중':'다른 기기가 조종 중'):'조종 가능';
 setFieldText('controlSummary',owner);
 const nav=status?.navigation;
 const nativeLabel=navLabels[nav?.state];
 const run=mission.busy||mission.state==='failed'||mission.state==='complete';
 const navText=run?mission.summary:nativeLabel;
 const distance=nav?.distance_remaining;
 const showDistance=nav?.state==='active'&&Number.isFinite(distance)&&distance>=0
  &&(!mission.busy||nav.goal_id===mission.goalId);
 setFieldText('fieldNav',fresh&&navText?`자율주행 · ${navText}${showDistance?' · 남은 거리 약 '+distance.toFixed(2)+' m':''}`:'');
 $('fieldNav').hidden=!$('fieldNav').textContent;
 const warnings=(Array.isArray(status?.warnings)?status.warnings:[]).filter(w=>typeof w==='string'&&w.trim());
 let warning='';
 if(fresh){
  if(status.estop?.is_latched)warning='비상 정지 작동';
  else if(warnings.length)warning=warnings[0];
  else if(status.mode==='navigation_blocked')warning='자율주행 안전 감독 중단';
  else if(status.system?.throttled?.is_undervoltage_now===true)warning='저전압 감지';
 }
 setFieldText('fieldWarning',warning);
 $('fieldWarning').hidden=!warning;
}
function renderWorkflows(){
 updateInitialPose();
 const owns=ownsControl(),canUse=owns&&nativeInfo?.is_read_only!==true&&!status?.estop?.is_latched;
 const available=nativeInfo?.features?.has_navigation===true&&diagnostics?.devices?.lekiwi_motor===true&&diagnostics?.devices?.ydlidar===true;
 const mappingProcess=status?.processes?.mapping,mapState=mappingProcess?.state,creating=processActive('mapping');
 const mappingBusy=creating||['starting','stopping'].includes(mapState);
 const lastSave=status?.processes?.save_map;
 const save=mappingBusy&&lastSave?.since<mappingProcess?.since?null:lastSave;
 const mapSeen=lastMapAt>0&&performance.now()-lastMapAt<3000;
 const nav=status?.processes?.navigation,selected=$('navigationMap').value;
 const matchingMap=processActive('navigation')&&!!selected&&nav?.map===selected;
 const guardFailed=status?.mode==='navigation_blocked'||status?.warnings?.some(message=>typeof message==='string'&&message.includes('자율 주행 감독 도구가 끝나'))===true;
 const explore=$('mission').value==='explore',routeMode=$('mission').value==='route';
 const localized=navigationIsLocalized(explore);
 if(!localized)clearNavigationTarget();
 const stoppingNav=!!navStopRequest||nav?.state==='stopping';
 const haveGoal=routeMode?route.length>0:!!target;
 $('mappingArm').disabled=$('arm').disabled;
 $('mappingArm').textContent=$('arm').textContent;
 $('mappingStart').disabled=!canUse||!available||!processActive('bringup')||mission.busy||['running','external','starting','stopping'].includes(mapState)||canStopNavigation()||stoppingNav;
 $('mappingStop').disabled=!canUse||!creating||mission.busy;
 $('mapSave').disabled=!canUse||!creating||!mapSeen||save?.state==='running'||savingRequest||mission.busy;
 $('mappingPause').disabled=!creating||!canUse||mission.busy;
 $('mappingPause').textContent=mappingPaused?'조종 계속':'조종 일시정지';
 if(direction&&!canUsePad())stop();
 document.querySelectorAll('[data-map-dir]').forEach(button=>button.disabled=!canMapDrive());
 const mapLevel=padLevels('mapping').at(-1),mapSlider=$('mappingSpeed'),scale=speedScale('mapping');
 mapSlider.disabled=!mapLevel;
 $('mappingSpeedDetail').textContent=mapLevel
  ? `${speedLabel()} · 이동 ${(mapLevel[0]*scale).toFixed(3)} m/s · 회전 ${(mapLevel[1]*scale).toFixed(3)} rad/s`
  : '속도 정책 응답 대기';
 const savedFile=savedMaps.find(map=>map.is_last);
 const saveFailed=save?.state==='failed'&&!(savedFile?.modified>=save.since);
 const mappingHint=!conn.isOpen?'로봇 연결을 확인하세요.':mapState==='starting'?'지도 작성 준비 중입니다.':savingRequest||save?.state==='running'?'지도를 저장하는 중입니다.':saveFailed?`지도 저장 실패 · ${save.detail||'다시 시도하세요.'}`:save?.state==='succeeded'&&save.map?`저장 완료 · ${save.map}`:savedFile?.modified>=save?.since?`저장됨 · ${savedFile.name}`:creating?(mappingPaused?'조종 일시정지 · 지도 작성은 계속됩니다.':mapSeen?'미니맵 수신 중 · 천천히 이동하며 지도를 작성하세요.':'지도 수신 대기 중입니다.'):!available?'지도 작성에 필요한 모터·LiDAR 연결 및 실행 프로필을 확인하세요.':'조종을 시작한 뒤 지도 작성을 켜세요.';
 $('mappingState').textContent=mappingHint;
 const saveStatus=$('mappingSaveStatus');
 saveStatus.hidden=!(savingRequest||save?.state==='running'||saveFailed||save?.state==='succeeded');
 if(!saveStatus.hidden&&saveStatus.textContent!==mappingHint)saveStatus.textContent=mappingHint;
 const savedMapAvailable=save?.state==='succeeded'&&savedMaps.some(map=>map.name===save.map);
 $('navigateSavedMap').hidden=!savedMapAvailable;
 $('navigateSavedMap').disabled=openingSavedMap||mission.busy||savingRequest||(creating&&!canUse);
 $('navigateSavedMap').textContent=creating?'지도 작성 종료 후 저장 지도로 이동':'저장 지도로 이동';
 markStep('mappingSteps',save?.state==='succeeded'||save?.state==='running'?2:creating||mapState==='starting'?1:0);
 $('openNavigation').disabled=!selected||mission.busy;
 const canEdit=owns&&nativeInfo?.is_read_only!==true&&!mission.busy&&!mapEditing;
 $('mapManagementAccess').hidden=owns;
 $('mapManagementAccess').disabled=!conn.isOpen||nativeInfo?.is_read_only===true;
 $('saveMapLabel').disabled=!selected||!canEdit;
 const mapInUse=creating||savingRequest||save?.state==='running'||['starting','running','external','stopping'].includes(nav?.state);
 $('deleteMap').disabled=!selected||!canEdit||library.map_management!==true||mapInUse;
 const hint=!selected?'':library.map_management!==true?'지도 삭제는 제어 서비스 업데이트 후 사용할 수 있습니다.':
  mapInUse?'지도 작성·저장·주행 준비를 종료하면 삭제할 수 있습니다.':
  !owns?'관리 권한을 받으면 지도 이름을 바꾸거나 삭제할 수 있습니다.':'';
 if($('mapManagementHint').textContent!==hint)$('mapManagementHint').textContent=hint;
 $('navStart').disabled=!conn.isOpen||nativeInfo?.is_read_only===true||status?.estop?.is_latched||arming||!available||!selected||mission.busy||navRequested||mappingBusy||canStopNavigation()||stoppingNav;
 if(rackHandoffStarting||pickMotionLocked())$('navStart').disabled=true;
 $('endMappingForNav').hidden=!creating||explore;
 $('endMappingForNav').disabled=!canUse||savingRequest||save?.state==='running'||mission.busy;
 $('navStop').hidden=!canStopNavigation()&&!stoppingNav&&!navRequested;
 $('navStop').disabled=!owns||nativeInfo?.is_read_only===true||stoppingNav;
 $('missionStart').disabled=!canUse||!available||mission.busy||navRequested||stoppingNav||status?.motor?.ready!==true||!localized||(!explore&&guardFailed)||(explore?!creating:!matchingMap||!haveGoal)||(pathMode()&&(!pathAccepted||pathChecking))||($('mission').value==='rack'&&(!$('rackLoaded').checked||pathAccepted?.rackDistanceMatched===false));
 if(rackHandoffStarting||pickMotionBlocksBase()){
  $('missionStart').disabled=true;
  $('mappingStart').disabled=true;
  if($('powerOn'))$('powerOn').disabled=true;
 }
 const canPath=canEditPath()&&!pathChecking;
 $('pathFeedback').hidden=!pathMode()||!localized;
 $('pathEditor').hidden=!pathMode()||!localized||mission.busy;
 $('pathAdd').disabled=!canPath||!target||pathVias.length>=viaLimit();
 $('pathAdd').setAttribute('aria-pressed',String(addVia));
 $('pathUndo').disabled=!canPath||!pathHistory.length;
 $('pathRefresh').disabled=!canPath||!target;
 $('rackApproach').hidden=$('mission').value!=='rack';
 $('rackPick').disabled=!canPath;
  $('rackUseForPickPlace').disabled=!canPath||!pathAccepted?.rackFace||pathAccepted.rackDistanceMatched===false;
 $('rackPick').setAttribute('aria-pressed',String(rackPicking));
 $('pathPoints').querySelectorAll('button').forEach(button=>button.disabled=!canPath);
 if($('pathStatus').textContent!==pathMessage)$('pathStatus').textContent=pathMessage;
 const margin=pathAccepted?.margin;
 $('goalMargin').hidden=!Number.isFinite(margin)||mission.busy;
 $('goalMargin').textContent=Number.isFinite(margin)?`목표 중심에서 이동 제한 영역까지 ${margin>=.60?'60cm 이상':`약 ${Math.round(margin*100)}cm`} · 점선 원` : '';
 $('pathLineLegend').hidden=!pathAccepted&&!mission.busy;
 $('pathLineLegend').textContent=mission.busy?'파란 실선은 Nav2가 현재 계산한 경로입니다.':'민트 점선은 비용 지도를 기준으로 정리한 예상 경로입니다. 운행 중 경로는 바뀔 수 있습니다.';
 const canCancelMission=owns&&mission.busy&&!['sending','canceling','await_stop'].includes(mission.state);
 if(pendingMissionStart&&(!canUse||!freshStatus()||!localized||!matchingMap||!available||guardFailed||stoppingNav||status?.motor?.ready!==true))cancelPendingMissionStart();
 $('missionStop').disabled=!canCancelMission&&!pendingMissionStart;
 $('missionStop').hidden=!mission.busy&&!pendingMissionStart;
 $('missionStop').textContent=pendingMissionStart?'시작 요청 취소':'운행 종료';
 $('missionHome').disabled=!owns||!mission.canReturn;
 $('missionHome').hidden=!mission.busy;
 $('missionStart').hidden=mission.busy||!!pendingMissionStart;
 $('navSetupLabel').textContent=matchingMap?`${mapName(selected)} · ${$('mission').selectedOptions[0]?.textContent??''}`:'지도와 운행 방식';
 $('navigationMap').disabled=mission.busy;
 $('mission').disabled=mission.busy;
 setNavigationTools(canUse&&!initialRequest&&!status?.navigation?.initial_pose_pending&&!mission.busy&&!explore&&matchingMap&&!guardFailed&&!stoppingNav,localized);
 const executing=!stoppingNav&&!guardFailed&&(['running','returning'].includes(mission.state)||(explore&&status?.exploration?.state==='running'));
 markStep('navigationSteps',executing?2:(explore?creating:matchingMap)&&localized?1:0);
 $('navigationReady').textContent=!conn.isOpen?'로봇 연결을 다시 확인하는 중입니다. 주행 요청은 자동 재전송하지 않습니다.':stoppingNav?'지도 주행 종료 확인 중입니다.':nav?.state==='failed'?`지도 주행 실패 · ${nav.detail||'다시 시도하세요.'}`:guardFailed?(canStopNavigation()?'주행 안전 감독이 종료됐습니다. 지도 주행을 종료한 뒤 다시 준비하세요.':'주행 안전 감독이 종료됐습니다. 상태를 확인한 뒤 다시 준비하세요.'):navRequested?'주행 준비 요청을 보내고 있습니다.':nav?.state==='starting'?'주행을 준비하고 있습니다.':!available?'자율주행에 필요한 모터·LiDAR 연결 및 실행 프로필을 확인하세요.':!owns?'먼저 조종 탭에서 조종을 시작하세요.':explore?(creating?'지도 작성 중 · 로봇 위치가 표시되면 탐색할 수 있습니다.':'지도 관리에서 지도 작성을 먼저 시작하세요.'):creating?'지도 작성 종료 후 저장한 지도로 주행을 준비하세요.':processActive('navigation')&&!matchingMap?'실행 중인 지도와 선택한 지도가 다르거나 실행 지도를 확인할 수 없습니다.':!matchingMap?'지도를 고른 뒤 주행을 준비하세요.':!localized?'지도 도구의 초기위치로 로봇 위치와 방향을 지정하세요.':status?.motor?.ready!==true?'초기 위치 확인 완료 · 안전 감독의 바퀴 준비 응답을 기다리는 중입니다.':'현재 위치 확인 · 목적지를 선택하고 운행을 시작하세요.';
 if(!owns&&conn.isOpen&&available&&selected&&!explore&&!creating&&!canStopNavigation()&&!navRequested&&!stoppingNav&&nav?.state!=='failed')$('navigationReady').textContent='이 화면에서 주행 준비를 누르면 조종권을 요청합니다.';
 $('missionState').textContent=mission.summary;
 if(!mission.busy)navigation.setPlan(null);
 if(initialRequest||status?.navigation?.initial_pose_pending)$('navigationReady').textContent='새 초기 위치를 센서로 확인하는 중입니다.';
 $('selectedGoal').textContent=target?`선택한 목표 · X ${target.x.toFixed(2)} m · Y ${target.y.toFixed(2)} m`:'목표 도구로 지도에서 목적지를 선택하세요.';
 renderRackHandoff();
}
function render(){
 for(const id of ['bringup','powerOn','powerOff','mappingStart','mappingStop','mapSave','navStart','missionStart','navSpeed'])if($(id))$(id).disabled=!conn.isOpen;
 document.querySelectorAll('[data-api]').forEach(b=>b.disabled=!conn.isOpen);
 const motorUnavailable=diagnostics?.devices?.lekiwi_motor!==true,nativeReadOnly=nativeInfo?.is_read_only===true;
 const autonomousUnavailable=motorUnavailable||diagnostics?.devices?.ydlidar!==true;
 if(motorUnavailable||nativeReadOnly)for(const id of ['bringup','powerOn'])if($(id))$(id).disabled=true;
 if(autonomousUnavailable||nativeReadOnly)for(const id of ['mappingStart','navStart','missionStart'])if($(id))$(id).disabled=true;
 const levels=status?.teleop?.pads?.drive?.levels??[];
 $('speed').disabled=!levels.length;
 const level=levels[nativeLevel()];$('speedLabel').textContent=speedLabel();$('speedDetail').textContent=level?`적용 가능한 이동 ${(level[0]*speedScale()).toFixed(3)} m/s · 회전 ${(level[1]*speedScale()).toFixed(3)} rad/s`:'속도 정책 응답 대기';document.querySelectorAll('[data-speed]').forEach(b=>b.classList.toggle('selected',b.dataset.speed===$('speed').value));
 $('speedSource').textContent=levels.length?`최대 ${levels.at(-1)[0].toFixed(2)} m/s · ${status?.teleop?.limits?.source==='default'?'베이스 피드백 대기 중인 엔진 기본 상한':'로보시지 베이스에서 읽은 상한'}`:'속도 정책 응답 대기';
 $('readiness').textContent=readinessText(diagnostics?.devices,status,nativeInfo,conn.isOpen);
 document.querySelectorAll('[data-dir]').forEach(b=>b.disabled=tab!=='drive'||!canDrive());
 const otherOperator=!!status?.control?.holder?.client_id&&!ownsControl();
 $('arm').disabled=arming||!conn.isOpen||otherOperator||nativeReadOnly||motorUnavailable||mission.busy||status?.motor?.ready===true;
 $('arm').textContent=arming?'준비 중…':otherOperator?'다른 기기 조종 중':status?.motor?.ready&&ownsControl()?'조종 중':'조종 시작';
 $('motorState').textContent=`모터 준비 피드백: ${status?.motor?.ready===true?'준비됨':status?.motor?.ready===false?'비활성':'확인 불가'}`;
 renderFieldStatus();pressed();
 syncNavigationMap();
 mapping.setRobot(lastMapAt?status?.pose?.map:null,status?.pose?.odom);
 navigation.setRobot(navOverlayKey?status?.pose?.map:null,status?.pose?.odom);
 renderWorkflows();
 if(tab!=='system'||document.hidden)return;
 const receipt=$('lastStatusTime');
 if(statusReceivedAt){
  const when=new Date(statusReceivedAt);
  receipt.dateTime=when.toISOString();
  receipt.textContent=when.toLocaleTimeString('ko-KR');
 }
 const warningList=$('nativeWarnings');
 const warnings=Array.isArray(status?.warnings)?status.warnings.filter(w=>typeof w==='string'&&w.trim()):[];
 if(warningList.dataset.snapshot!==JSON.stringify(warnings)){
  warningList.replaceChildren(...warnings.map(text=>{const line=document.createElement('li');line.textContent=text;return line;}));
  warningList.dataset.snapshot=JSON.stringify(warnings);
 }
 warningList.hidden=!warnings.length;
 const sys=status?.system??{},gib=n=>Number.isFinite(n)?(n/1073741824).toFixed(2)+' GB':'미확인';
 const envelope=diagnostics?.geometry_confirmed?diagnostics?.envelope:null;
 const footprint=envelope?`${(envelope.width*100).toFixed(1)} × ${(envelope.depth*100).toFixed(1)} × ${(envelope.height*100).toFixed(1)} cm`:'기기 외곽 미확인';
 const facts={'연결':$('link').textContent,'CPU 사용률':sys.cpu_percent==null?'미확인':sys.cpu_percent+'%','CPU 온도':sys.cpu_temp==null?'미확인':sys.cpu_temp+' °C','메모리':gib(sys.memory_used)+' / '+gib(sys.memory_total),'저장장치 사용률':sys.disk_percent==null?'미확인':sys.disk_percent+'%','가동 시간':sys.uptime==null?'미확인':Math.floor(sys.uptime/60)+'분','ROS 도메인':status?.ros?.domain_id??'미확인','USB 모터':deviceLabel(diagnostics?.devices?.lekiwi_motor),'USB LiDAR':deviceLabel(diagnostics?.devices?.ydlidar),'바퀴 준비':status?.motor?.ready===true?'준비됨':status?.motor?.ready===false?'비활성':'피드백 없음','제어권':$('controlSummary').textContent,'기기 외곽':footprint,'충돌 계산 반경':Number.isFinite(envelope?.radius)?`${(envelope.radius*100).toFixed(1)} cm`:'미확인','저전압':sys.throttled?.is_undervoltage_now===true?'감지됨':sys.throttled?.is_undervoltage_now===false?'현재 감지 없음':'미확인','지도 생성':status?.processes?.mapping?.state??'미확인','내비게이션':status?.processes?.navigation?.state??'미확인'};
 for(const [key,label] of [['scan','LiDAR 수신 경과'],['odom','오도메트리 수신 경과']]){
  const age=status?.ages?.[key];
  facts[label]=Number.isFinite(age)&&age>=0?age.toFixed(1)+'초':'미확인';
 }
 const signature=JSON.stringify(facts);
 if($('systemFacts').dataset.snapshot!==signature){
  $('systemFacts').replaceChildren();
  for(const[key,value]of Object.entries(facts)){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=key;dd.textContent=String(value);$('systemFacts').append(dt,dd);}
  $('systemFacts').dataset.snapshot=signature;
 }
}
function resetMappingView(){
 lastMapAt=0;
 mappingSequence=null;
 liveMap=null;
 mapping.setMap(null);
 mapping.clearTrail();
 mapping.setRobot(null);
 mapping.setScan(null);
}
function updateMappingRun(){
 const process=status?.processes?.mapping;
 const run=processActive('mapping')?`${process.pid??''}:${process.since??''}`:null;
 if(run===mappingRun)return;
 mappingRun=run;
 resetMappingView();
}
conn.on('status',m=>{status=m.status??m;statusReceivedAt=Date.now();watchPickMotion(status);watchRackHandoff(status);updateMappingRun();render();const save=status.processes?.save_map;if(save?.state==='succeeded'&&save.map){const key=JSON.stringify([save.map,save.since]);if(key!==lastSavedMap){lastSavedMap=key;reloadMaps(save.map);}}if(!updatingMission){updatingMission=true;observeRackHandoff(status).catch(e=>tell(e.message)).finally(()=>{updatingMission=false;$('missionState').textContent=mission.summary;renderWorkflows();});}});
conn.on('link',state=>{
 renderFieldStatus();
 if(state==='open'){
  const client=conn.clientId;
  loadLibrary().then(()=>{if(conn.isOpen&&client===conn.clientId)return reloadMaps();});
 }else{
  startGeneration++;
  cancelPendingMissionStart();
  resetRackHandoff(rackHandoffRun?'연결이 끊겨 랙 이동을 중단했습니다.':'');
  abandonPickMotion();
  rackHandoffApproach=null;
  rackHandoffRun=false;
  clearTimeout(initialRequest?.timer);
  initialRequest=null;
  mission.disconnected();
  stop();
  resetPath();
  mappingPaused=true;
  status=null;
  nativeInfo=null;
  diagnostics=null;
  mappingRun=null;
  mapListRequest++;
  resetMappingView();
  render();
 }
});
conn.on('map',message=>{
 if(mappingRun!==null&&message?.info&&message.png&&Number.isSafeInteger(message.seq)){
  // The gateway can send its cached map first. Wait for a newer live grid.
  if(mappingSequence!==null&&message.seq>mappingSequence){
   lastMapAt=performance.now();
   liveMap=message;
   mapping.setMap(message);
  }
  mappingSequence=Math.max(mappingSequence??0,message.seq);
 }
 syncNavigationMap();
 renderWorkflows();
});
conn.on('scan',message=>{
 if(lastMapAt)mapping.setScan(message);
 if(navOverlayKey)navigation.setScan(message);
});
conn.on('plan',m=>{if(mission.busy&&!initialRequest&&navOverlayKey?.startsWith('navigation:'))navigation.setPlan(m);});
conn.on('event',m=>tell(m.message));
$('speed').oninput=()=>setManualSpeed($('speed').value);
$('mappingSpeed').oninput=()=>setManualSpeed($('mappingSpeed').value);
function showMappingWorkspace(){
 if(tab==='maps'&&window.matchMedia('(max-width:759px)').matches){
  $('mappingWorkspace').scrollIntoView({block:'start'});
 }
}
function selectScreen(screen){
 const next=screen==='record'?'maps':screen==='autonomy'?'auto':screen;
 if(next!==tab)cancelPendingMissionStart();
 if(rackHandoffStarting&&next!==tab)startGeneration++;
 if(tab==='pick-place'&&next!==tab&&PICK_MOTION_ACTIVE.includes(pickMotionRun?.phase))stopPickMotion();
 stop();
 tab=next;
 updateOperations();
 document.querySelectorAll('.screen').forEach(p=>p.hidden=p.id!=='screen-'+screen);
 document.querySelectorAll('nav [data-screen]').forEach(button=>button.setAttribute('aria-current',button.dataset.screen===screen?'page':'false'));
 render();
 subscribeCamera();
 window.dispatchEvent(new Event('resize'));
 window.scrollTo(0,0);
}
document.querySelectorAll('nav [data-screen]').forEach(button=>button.onclick=()=>selectScreen(button.dataset.screen));
$('openNavigation').onclick=()=>{if($('mission').value==='explore'){$('mission').value='goal';missionHelp();}selectScreen('autonomy');};
$('navigateSavedMap').onclick=async()=>{
 const name=status?.processes?.save_map?.map;
 if(openingSavedMap||!name)return;
 const client=conn.clientId;
 openingSavedMap=true;renderWorkflows();
 try{
  if(processActive('mapping')&&!(await post('/api/process/stop',{name:'mapping'}))?.ok)return;
  if(tab!=='maps'||!conn.isOpen||client!==conn.clientId)return;
  selectMap(name);
  $('openNavigation').onclick();
 }finally{openingSavedMap=false;renderWorkflows();}
};
document.querySelectorAll('[data-api]').forEach(b=>b.onclick=()=>post(b.dataset.api));
const commands={bringup:['/api/process/start',{name:'bringup',options:{use_camera:true}}],powerOn:['/api/motor/power',{enabled:true}],powerOff:['/api/motor/power',{enabled:false}],mappingStart:['/api/process/start',{name:'mapping',options:{}}],mappingStop:['/api/process/stop',{name:'mapping'}]};
for(const[id,[path,body]]of Object.entries(commands))if($(id))$(id).onclick=()=>{if(id!=='powerOn'||!pickMotionBlocksBase())return post(path,body);};
$('mappingStart').onclick=async()=>{if(pickMotionBlocksBase())return;mappingPaused=false;resetMappingView();const [path,body]=commands.mappingStart;const result=await post(path,body);renderWorkflows();if(result?.ok)showMappingWorkspace();};
$('mapSave').onclick=async()=>{
 if(savingRequest)return;
 savingRequest=true;
 renderWorkflows();
 try{await post('/api/map/save',{});}finally{savingRequest=false;renderWorkflows();}
};
$('endMappingForNav').onclick=()=>post('/api/process/stop',{name:'mapping'});
$('mappingPause').onclick=()=>{stop();mappingPaused=!mappingPaused;renderWorkflows();};
$('zero').onclick=async()=>{
 startGeneration++;
 cancelPendingMissionStart();
 stop();
 const pickStop=stopPickMotion();
 if(!conn.isOpen||!status){tell('연결을 복구한 뒤 정지 상태를 확인하세요.');return false;}
 if(!ownsControl())return await pickStop&&!mission.busy;
 const client=conn.clientId;
 // Disarm wheels immediately; launch shutdown must not delay the stop request.
 const offPromise=conn.post('/api/motor/power',{enabled:false});
 const navigationStop=canStopNavigation()||navRequested||status?.processes?.navigation?.state==='stopping'
  ? stopNavigation() : null;
 const missionStop=!navigationStop&&mission.busy?mission.cancel().catch(e=>tell(e.message)):null;
 const off=await offPromise;
 if(!off?.ok){tell(off?.message??'바퀴 전원 OFF 확인 실패');return false;}
 if(navigationStop&&!await navigationStop)return false;
 if(missionStop)await missionStop;
 if(!await pickStop)return false;
 if(!conn.isOpen||client!==conn.clientId)return false;
 if(nativeInfo?.runtime_profile==='wheel_only'&&status?.processes?.bringup?.is_managed===true){
  const ended=await conn.post('/api/process/stop',{name:'bringup'});
  if(!ended?.ok){tell(ended?.message??'바퀴 실행 종료 실패');return false;}
  const until=Date.now()+20000;
  while(['running','starting','stopping','external'].includes(status?.processes?.bringup?.state)){
   if(Date.now()>until||!conn.isOpen||client!==conn.clientId){tell('바퀴 실행 종료를 확인하지 못했습니다.');return false;}
   await new Promise(r=>setTimeout(r,100));
  }
 }
 const released=await conn.post('/api/control/release');
 if(!released?.ok){tell(released?.message??'제어권 해제 확인 실패');return false;}
 return !mission.busy;
};
async function prepareControl(enableManualTorque){
 if(arming||rackHandoffStarting||(enableManualTorque?pickMotionBlocksBase():pickMotionLocked())||document.hidden)return false;
 const token=++startGeneration,client=conn.clientId,screen=tab;
 const canceled=()=>token!==startGeneration||document.hidden||!conn.isOpen||client!==conn.clientId||screen!==tab||(!enableManualTorque&&!!navStopRequest);
 let acquired=false,prepared=false;
 arming=true;render();
 try{
  if(!ownsControl()){
   acquired=(await conn.post('/api/control/acquire'))?.ok===true;
   if(!acquired)return false;
  }
  if(canceled())return false;
  if(!processActive('bringup')){
   if(status?.processes?.bringup?.state!=='starting'&&!(await conn.post('/api/process/start',{name:'bringup',options:{use_camera:true}}))?.ok)return false;
   const deadline=Date.now()+30000;
   while(!processActive('bringup')){
    if(canceled())return false;
    if(status?.processes?.bringup?.state==='failed')throw Error(status.processes.bringup.detail||'로봇 실행 실패');
    if(Date.now()>deadline)throw Error('로봇 연결 준비 시간 초과');
    await new Promise(resolve=>setTimeout(resolve,200));
   }
  }
  if(canceled())return false;
  prepared=!enableManualTorque||(await conn.post('/api/motor/power',{enabled:true}))?.ok===true;
  return prepared;
 }catch(error){tell(error.message);return false;}
 finally{
  if(acquired&&!prepared&&conn.isOpen&&client===conn.clientId)await conn.post('/api/control/release');
  arming=false;render();
 }
}
$('arm').onclick=()=>prepareControl(true);
$('mappingArm').onclick=async()=>{if(await prepareControl(true)&&processActive('mapping'))showMappingWorkspace();};

document.querySelectorAll('[data-dir],[data-map-dir]').forEach(button=>{
 button.onclick=()=>{
  if(button.disabled||!canUsePad())return;
  toggleDirection(button.dataset.mapDir??button.dataset.dir);
 };
 button.oncontextmenu=event=>event.preventDefault();
});
document.querySelectorAll('[data-speed]').forEach(b=>b.onclick=()=>{setManualSpeed(b.dataset.speed);});
window.addEventListener('blur',stop);
window.addEventListener('pagehide',()=>{stop();stopPickMotion();});
document.addEventListener('visibilitychange',()=>{
 if(!document.hidden)return;
 cancelPendingMissionStart();
 if(rackHandoffStarting)startGeneration++;
 stop();
 stopPickMotion();
 if(mission.busy){
  if(canStopNavigation()||navRequested)stopNavigation();
  else mission.cancel('stopped','화면이 숨겨져 운행을 종료했습니다');
 }
});
// Native pad also sends neutral while idle: stop/power transitions require it.
setInterval(()=>{
 if(direction&&!canUsePad())stop();
 if(!conn.isOpen||document.hidden||arming||pickMotionBlocksBase()||mission.busy||status?.control?.holder?.client_id!==conn.clientId)return;
 const pad=tab==='maps'?'mapping':'drive';
 const[x,y,yaw]=direction??[0,0,0],scale=speedScale(pad);
 conn.send({type:'teleop',pad,level:nativeLevel(pad),x:x*scale,y:y*scale,yaw:yaw*scale});
},50);
function selectMap(name){
 const previous=$('navigationMap').dataset.selected??'';
 $('navigationMap').value=name;
 name=$('navigationMap').value;
 $('navigationMap').dataset.selected=name;
 if(previous!==name){resetPath();restoreRoute(false);}
 const selected=savedMaps.find(map=>map.name===name);
 if(selected){
  const url='/api/maps/preview?name='+encodeURIComponent(name);
  $('preview').src=url;
  $('preview').hidden=false;
  if(savedGrid?.name!==name||savedGrid?.modified!==selected.modified){
   const [x,y,yaw]=selected.origin??[];
   navigation.setMap(null);
   navigation.clearTrail();
   savedGrid={name,modified:selected.modified,url,info:{width:selected.width,height:selected.height,resolution:selected.resolution,origin:{x,y,yaw}}};
  }
 }else{
  savedGrid=null;
  $('preview').removeAttribute('src');$('preview').hidden=true;
 }
 $('mapList').querySelectorAll('button').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.name===name)));
 syncNavigationMap();
 renderWorkflows();
}
async function reloadMaps(preferred){
 const request=++mapListRequest;
 const data=await conn.get('/api/maps');
 if(!data||request!==mapListRequest)return;
 savedMaps=data.maps??[];
 const current=$('navigationMap').value;
 $('mapList').replaceChildren();$('navigationMap').replaceChildren();
 for(const m of savedMaps){const button=document.createElement('button');button.type='button';button.dataset.name=m.name;const label=mapName(m.name);button.textContent=`${label} · ${(m.width*m.resolution).toFixed(1)} × ${(m.height*m.resolution).toFixed(1)} m`;button.title=m.name;button.onclick=()=>{if(!mission.busy)selectMap(m.name);};$('mapList').append(button);const option=new Option(label,m.name);option.title=m.name;$('navigationMap').append(option);}
 const name=[typeof preferred==='string'?preferred:null,current,status?.processes?.navigation?.map,savedMaps.find(map=>map.is_last)?.name,savedMaps[0]?.name].find(candidate=>savedMaps.some(item=>item.name===candidate));
 selectMap(name??'');
 pickPlace.setMaps(savedMaps.map(map=>({...map,label:mapName(map.name)})),name);
}
$('reloadMaps').onclick=reloadMaps;
let navStartRequest=null;
$('navStart').onclick=async()=>{
 if(navRequested||navStopRequest||rackHandoffStarting||pickMotionLocked())return;
 const map=$('navigationMap').value;
 navRequested=true;renderWorkflows();
 navStartRequest=(async()=>{
 if(!await prepareControl(false)||navStopRequest||tab!=='auto'||$('navigationMap').value!==map||document.hidden)return;
  return post('/api/process/start',{name:'navigation',options:{map}});
 })();
 try{
  const prepared=await navStartRequest;
  if(prepared?.ok&&tab==='auto'&&matchMedia('(max-width:759px)').matches){
   $('navSetup').open=false;
   $('navigationWorkspace').scrollIntoView({block:'start'});
  }
 }
 finally{navStartRequest=null;navRequested=false;renderWorkflows();}
};
function stopNavigation(){
 cancelPendingMissionStart();
 if(navStopRequest)return navStopRequest;
 if(rackHandoffStarting||rackHandoffRun)resetRackHandoff(mission.state==='failed'?mission.summary:'랙 이동을 종료했습니다.');
 const client=conn.clientId;
 if(!['failed','complete'].includes(mission.state))mission.invalidate('지도 주행 종료 확인 중');
 navStopRequest=(async()=>{
  if(navStartRequest&&!canStopNavigation())await navStartRequest;
  if(!conn.isOpen||client!==conn.clientId)return false;
  const before=status;
  if(status?.processes?.navigation?.state!=='stopping'){
   const stopped=await post('/api/process/stop',{name:'navigation'});
   if(!stopped?.ok)return false;
  }
  const snapshot=['stopped','failed'].includes(before?.processes?.navigation?.state)
   ? await conn.get('/api/status') : null;
  const confirmed=snapshot?.processes?.navigation;
  const until=Date.now()+38000;
  while(conn.isOpen&&client===conn.clientId&&Date.now()<until){
   const nav=['stopped','failed'].includes(confirmed?.state)
    ? confirmed : (status!==before?status:null)?.processes?.navigation;
   if(['stopped','failed'].includes(nav?.state)){
    if(mission.state!=='complete'&&(mission.state!=='failed'||(nav.state==='failed'&&nav.detail))){
     mission.invalidate(nav.detail||'지도 주행 종료',nav.state==='failed'?'failed':'stopped');
    }
    return true;
   }
   await new Promise(resolve=>setTimeout(resolve,100));
  }
  tell('지도 주행 종료를 확인하지 못했습니다.');
  return false;
 })().finally(()=>{navStopRequest=null;renderWorkflows();});
 renderWorkflows();
 return navStopRequest;
}
$('navStop').onclick=stopNavigation;
$('navSpeed').oninput=()=>{$('navSpeedLabel').textContent=$('navSpeed').value+'%';};$('navSpeed').onchange=()=>post('/api/nav/speed',{percent:Number($('navSpeed').value)});
$('pathAdd').onclick=()=>{
 rackPicking=false;
 addVia=!addVia;
 if(addVia)$('navigationView').querySelector('button[data-tool="goal"]')?.click();
 pathMessage=addVia?'지도에서 새 경유점 위치를 선택하세요.':pathAccepted?'경로 확인 완료.':'목표 경로를 다시 확인하세요.';
 renderWorkflows();
};
$('rackPick').onclick=()=>{
 addVia=false;rackPicking=!rackPicking;
 if(rackPicking)$('navigationView').querySelector('button[data-tool="goal"]')?.click();
 $('rackHint').textContent=rackPicking?'랙 표면을 누르고 화살표를 랙 쪽으로 맞춘 뒤 목표 선택을 누르세요.':RACK_HINT;
 renderWorkflows();
};
$('rackLoaded').onchange=renderWorkflows;
$('pathRefresh').onclick=()=>previewPath(pathVias,target);
$('pathUndo').onclick=async()=>{
 const prior=pathHistory.at(-1);
 if(prior&&await previewPath(prior.vias,prior.goal,{edit:true,remember:false,rackFace:prior.rackFace}))pathHistory.pop();
 renderWorkflows();
};
$('pathPoints').onclick=event=>{
 const button=event.target.closest('button[data-via-action]');
 if(!button||button.disabled)return;
 const index=Number(button.dataset.viaIndex),vias=pathVias.slice();
 const [point]=vias.splice(index,1);
 if(button.dataset.viaAction!=='remove')vias.splice(index+(button.dataset.viaAction==='up'?-1:1),0,point);
 previewPath(vias,target,{edit:true});
};
function cancelPendingMissionStart(){
 if(!pendingMissionStart)return;
 pendingMissionStart=null;
 tell('운행 시작 요청이 취소됐습니다. 다시 출발하려면 운행 시작을 누르세요.');
}
$('missionStart').onclick=async()=>{
 if(tab!=='auto'||pendingMissionStart||rackHandoffStarting||pickMotionBlocksBase())return;
 const request=Symbol();
 try{
  stop();
  const mode=$('mission').value;
  if(mode==='rack'&&(!pathAccepted?.rackFace||!$('rackLoaded').checked||pathAccepted.rackDistanceMatched===false))return;
  let validated=null;
  if(pathMode()){
   pendingMissionStart=request;
   validated=await previewPath(pathVias,target,{execution:true});
   if(pendingMissionStart!==request||!validated)return;
   pendingMissionStart=null;
  }
  if(mode==='rack'&&validated.rackDistanceMatched===false)return;
  if(mode!==$('mission').value||tab!=='auto'||!freshStatus()||!ownsControl()||document.hidden||mission.busy||status?.estop?.is_latched!==false||status?.motor?.ready!==true||navStopRequest||(mode==='rack'&&!$('rackLoaded').checked))return;
  if(mode==='rack'){
   const home=status.pose.map, next=validated.outward[0];
   if(!rackDepartureAligned(home,next))
    return tell('180° 회전 후 랙 쪽으로 전진할 수 있도록 출발 방향과 접근 경로를 확인하세요.');
   $('rackLoaded').checked=false;
  }
  const rackReference=mode==='rack'?{face:validated.rackFace,reference:RACK_LIDAR_REFERENCE,distanceCm:RACK_LIDAR_DISTANCE_CM,lidarOffset:{...RACK_LIDAR_OFFSET}}:null;
  const pending=mission.start({mode,rackReference,radius:Number($('radius').value),points:validated?.outward??(mode==='route'?route:[target]),validatedRoute:!!validated,cycles:Number($('cycles').value),seconds:Number($('duration').value)*60},status);
  if(validated)navigation.setPreview(null);
  renderWorkflows();await pending;
 }catch(e){tell(e.message);}finally{if(pendingMissionStart===request)pendingMissionStart=null;renderWorkflows();}
};
$('missionStop').onclick=()=>{if(!pendingMissionStart)return mission.cancel();cancelPendingMissionStart();renderWorkflows();};
$('missionHome').onclick=()=>mission.returnHome().catch(e=>tell(e.message));
function showRoute(){$('points').replaceChildren();route.forEach((p,i)=>{const li=document.createElement('li');li.textContent=`${i+1}. ${p.x.toFixed(2)}, ${p.y.toFixed(2)} m`;$('points').append(li);});renderWorkflows();}
$('addPoint').onclick=()=>{if(!target)return tell('지도에서 목표를 선택하세요');route.push({...target});showRoute();};
$('clearPoints').onclick=()=>{route=[];showRoute();};

let library={maps:{}};
async function loadLibrary(){const data=await conn.get('/api/library');if(data)library=data;}
function mapName(name){return library.maps?.[name]?.label?.trim()||name;}
function currentMeta(){return library.maps?.[$('navigationMap').value]??{label:'',route:[]};}
function restoreRoute(notify=true){route=currentMeta().route.map(p=>({...p}));$('mapLabel').value=currentMeta().label;showRoute();if(notify)tell('선택 지도에 저장된 경로를 불러왔습니다.');}
$('navigationMap').onchange=()=>selectMap($('navigationMap').value);
$('loadRoute').onclick=async()=>{await loadLibrary();restoreRoute();};
async function saveLibrary(includeRoute){const name=$('navigationMap').value;if(!name)return tell('지도를 먼저 선택하세요');const result=await conn.post('/api/library/route',{name,label:$('mapLabel').value,route:includeRoute?route:currentMeta().route});if(result?.ok){await loadLibrary();tell('지도 관리 정보를 저장했습니다.');}}
$('saveRoute').onclick=()=>saveLibrary(true);
$('mapManagementAccess').onclick=()=>conn.post('/api/control/acquire');
$('saveMapLabel').onclick=async()=>{
 const name=$('navigationMap').value;
 if(!name||mapEditing)return;
 const label=$('mapLabel').value.trim();
 const payload=library.map_management===true?{name,label}:{name,label,route:currentMeta().route};
 mapEditing=true;renderWorkflows();
 try{
  const result=await conn.post(library.map_management===true?'/api/library/rename':'/api/library/route',payload);
  if(result?.ok&&result.map){
   library.maps??={};library.maps[name]=result.map;
   if($('navigationMap').value===name)$('mapLabel').value=result.map.label;
   await reloadMaps($('navigationMap').value);
  }
 }finally{mapEditing=false;renderWorkflows();}
};
$('deleteMap').onclick=async()=>{
 const name=$('navigationMap').value;
 if(!name||$('deleteMap').disabled||!window.confirm(`“${mapName(name)}” 지도를 삭제할까요? 로봇의 지도 휴지통에서 복구할 수 있습니다.`))return;
 mapEditing=true;renderWorkflows();
 try{
  const result=await conn.post('/api/library/delete',{name});
  if(result?.ok){
   if(library.maps)delete library.maps[name];
   await reloadMaps();
  }
 }finally{mapEditing=false;renderWorkflows();}
};
$('exportMap').onclick=()=>{const name=$('navigationMap').value;if(!name)return tell('지도를 선택하세요');const a=document.createElement('a');a.href='/api/maps/export?name='+encodeURIComponent(name);a.download='map-export.zip';a.click();};

async function loadNativeInfo(){if(!conn.isOpen)return;const client=conn.clientId;const info=await conn.get('/api/info');if(info&&conn.isOpen&&client===conn.clientId){nativeInfo=info;render();}}
conn.on('link',state=>{if(state==='open')loadNativeInfo();});
let diagnosticsClient=null;
async function loadDiagnostics(){
 const client=conn.clientId;
 if(document.hidden||!conn.isOpen||diagnosticsClient===client)return;
 diagnosticsClient=client;
 try{
  const data=await conn.get('/api/mobile/diagnostics');
  if(conn.isOpen&&client===conn.clientId){diagnostics=data;render();}
 }finally{if(diagnosticsClient===client)diagnosticsClient=null;}
}
conn.on('link',state=>{if(state==='open')loadDiagnostics();});setInterval(loadDiagnostics,5000);
function missionHelp(){const mode=$('mission').value;resetPath();const help={goal:'지도에서 목표를 선택하고, 필요하면 경유점을 추가하거나 끌어서 옮기세요.',roundtrip:'가는 길과 돌아오는 길을 확인합니다. 도착한 뒤 방향을 돌려 경유점을 역순으로 지나 복귀합니다.',route:'지도에서 지점을 차례로 추가하고 반복 횟수를 지정합니다. 마지막에 출발점으로 돌아옵니다.',rack:'지도에서 랙 전면과 접근 방향을 지정하면 LiDAR 원점 기준 35cm 고정 목표를 확인합니다.'};$('missionHelp').textContent=help[mode];$('routeOptions').hidden=mode!=='route';$('cycles').closest('label').hidden=mode!=='route';$('radius').closest('label').hidden=mode!=='explore';$('savedMapSetup').hidden=mode==='explore';if(mode==='route'||mode==='explore')$('missionOptions').open=true;navigation.setMap(null);syncNavigationMap();renderWorkflows();}
function matchesPickArm(id){
 const expected=nativeInfo?.pick_motion_robot_id;
 return typeof expected==='string'&&/^[a-zA-Z0-9_-]{1,40}$/.test(expected)&&id===expected;
}
const freshAge=(age,limit)=>Number.isFinite(age)&&age>=0&&age<=limit;
const PICK_MOTION_ACTIVE=['starting','picking','lifting','stopping'];
const PICK_MOTION_PHASES=['idle',...PICK_MOTION_ACTIVE,'ready','failed','stopped'];
function pickMotionLocked(){
 return !!pickMotionCommand||!!pickMotionStopping||PICK_MOTION_ACTIVE.includes(pickMotionRun?.phase);
}
function pickMotionReady(){
 return pickMotionRun?.phase==='ready'&&pickMotionRun.confirmed&&!pickMotionRun.consumed&&!pickMotionRun.stopRequested
  &&pickMotionRun.clientId===conn.clientId&&freshAge((Date.now()-pickMotionRun.at)/1000,2.5);
}
function pickMotionBlocksBase(){
 return pickMotionLocked()||(pickMotionRun?.phase==='ready'&&!pickMotionRun.consumed&&!pickMotionRun.stopRequested);
}
function stoppedOdom(snapshot){
 const odom=snapshot?.odom;
 return freshAge(snapshot?.ages?.odom,.5)&&[odom?.x,odom?.y,odom?.yaw,odom?.vx,odom?.vy,odom?.wz].every(Number.isFinite)
  &&Math.hypot(odom.vx,odom.vy)<=.01&&Math.abs(odom.wz)<=.04;
}
function motorsMatch(snapshot,ids,enabled){
 return freshAge(snapshot?.ages?.motor_states,1)&&Array.isArray(snapshot.motors)
  &&ids.every(id=>snapshot.motors.some(motor=>motor.id===id&&motor.online===true&&motor.torque_enabled===enabled));
}
function pickMotionBaseIssue(snapshot,requireTorqueOff){
 if(['navigation','mapping'].some(name=>!['stopped','failed'].includes(snapshot.processes?.[name]?.state)))
  return '지도 주행과 지도 작성을 먼저 종료하세요.';
 if(!stoppedOdom(snapshot))return '오도메트리에서 로봇 정지를 확인할 수 없습니다.';
 if(requireTorqueOff&&(snapshot.motor?.ready!==false||!motorsMatch(snapshot,[7,8,9],false)))
  return '바퀴 3개 토크 OFF가 확인되어야 합니다.';
 return '';
}
function watchPickMotion(snapshot){
 const run=pickMotionRun;
 if(!run||run.stopRequested||!PICK_MOTION_ACTIVE.includes(run.phase))return;
 const issue=snapshot.estop?.is_latched!==false?'비상 정지 상태입니다.':pickMotionBaseIssue(snapshot,false);
 if(issue)stopPickMotion(issue);
}
function pickMotionStartIssue(){
 if(!conn.isOpen||!freshAge((Date.now()-conn.lastHeardAt)/1000,1.2)||!status)return '최신 로봇 상태를 기다리고 있습니다.';
 if(pickMotionLocked()||arming||mission.busy||rackHandoffStarting||rackHandoffRun)return '현재 작업을 먼저 마치세요.';
 if(!currentRackHandoff())return '먼저 이 지도의 35cm 랙 목표를 가져오세요.';
 if(nativeInfo?.features?.has_motor_msgs!==true||nativeInfo.is_read_only||status.estop?.is_latched!==false)
  return '장치와 비상 정지 상태를 확인하세요.';
 if(!ownsControl())return '팔 작업 준비를 눌러 제어권을 받으세요.';
 if(navRequested||navStopRequest)return '지도 주행이 종료될 때까지 기다리세요.';
 const baseIssue=pickMotionBaseIssue(status,true);
 if(baseIssue)return baseIssue;
 const arm=status.teleop_arm,pc=status.zmq_host;
 if(arm?.is_follower_present!==true||!freshAge(arm.follower_age,1.5)||!matchesPickArm(arm.follower?.robot_id)
  ||arm.is_session_active!==false||arm.leader?.is_relaying!==false||arm.follower.state!=='idle')
  return '등록된 팔이 연결되어 대기 중인지 확인하세요.';
 if(!freshAge(pc?.age,2.5)||pc.session!=='idle')return '다른 장치의 로봇 제어를 마칠 때까지 기다리세요.';
 if(!$('pickMotionSetup').checked)return '기록한 시작 자세와 작업 공간을 확인하세요.';
 if(pickMotionRun?.phase==='ready'&&!pickMotionRun.consumed)return '현재 들고 있는 팔레트의 랙 이동을 마치거나 팔 작업을 정지하세요.';
 return '';
}
function acceptPickMotion(run,reply){
 if(run!==pickMotionRun||!PICK_MOTION_PHASES.includes(reply?.phase)||typeof reply.run_id!=='string'||!reply.run_id
  ||(run.runId&&reply.run_id!==run.runId))return false;
 if(reply.phase==='idle')return false;
 run.runId=reply.run_id;
 run.phase=run.stopRequested&&['starting','picking','lifting','ready'].includes(reply.phase)?'stopping':reply.phase;
 run.message=typeof reply.message==='string'?reply.message:'';
 run.at=Date.now();
 return true;
}
function newPickMotionRequestId(){
 return Array.from(crypto.getRandomValues(new Uint8Array(16)),byte=>byte.toString(16).padStart(2,'0')).join('');
}
async function startPickMotion(){
 if(tab!=='pick-place'||document.hidden||pickMotionStartIssue())return;
 const run={requestId:newPickMotionRequestId(),runId:null,clientId:conn.clientId,phase:'starting',confirmed:false,consumed:false,stopRequested:false,at:0,message:'',revision:0};
 pickMotionRun=run;
 pickMotionCommand='start';
 pickMotionMessage='';
 $('pickMotionSetup').checked=false;
 $('rackPalletHeld').checked=false;
 renderWorkflows();
 try{
  const reply=await conn.post('/api/pick-motion/start',{request_id:run.requestId,confirm:true},true);
  if(run!==pickMotionRun)return;
  if(run.stopRequested){
   if(run.phase!=='stopped'&&reply.ok===true&&acceptPickMotion(run,reply))await stopPickMotion();
   return;
  }
  if(reply.ok!==true||!acceptPickMotion(run,reply)){
   pickMotionMessage=reply.message||'팔 작업을 시작하지 못했습니다.';
   if(run.runId||run.stopRequested){stopPickMotion();return;}
   // The request may have reached the proxy before the response failed. Find or stop it by request ID.
   if(reply.code==='disconnected'||reply.code==='failed')stopPickMotion();
   else run.phase='failed';
  }
 }finally{
  pickMotionCommand=null;
  renderWorkflows();
 }
}
async function confirmPickMotion(){
 const run=pickMotionRun;
 if(tab!=='pick-place'||document.hidden||!conn.isOpen||run?.clientId!==conn.clientId||pickMotionCommand
  ||!run.runId||run.phase!=='picking'||run.confirmed||run.stopRequested||!freshAge((Date.now()-run.at)/1000,2.5))return;
 pickMotionCommand='confirm';
 run.revision++;
 pickMotionMessage='';
 renderWorkflows();
 try{
  const reply=await conn.post('/api/pick-motion/confirm',{run_id:run.runId,confirm:true},true);
  if(run!==pickMotionRun||run.stopRequested)return;
  if(reply.ok===true&&acceptPickMotion(run,reply))run.confirmed=true;
  else pickMotionMessage=reply.message||'팔레트를 드는 요청을 확인하지 못했습니다.';
 }finally{
  pickMotionCommand=null;
  renderWorkflows();
 }
}
function stopPickMotion(reason=''){
 const run=pickMotionRun;
 if(pickMotionStopping)return pickMotionStopping;
 if(!run||run.consumed||!['ready',...PICK_MOTION_ACTIVE].includes(run.phase))return Promise.resolve(true);
 run.stopRequested=true;
 run.revision++;
 run.phase='stopping';
 if(reason)pickMotionMessage=reason;
 $('rackPalletHeld').checked=false;
 if(!conn.isOpen||run.clientId!==conn.clientId)return Promise.resolve(false);
 const body=run.runId?{run_id:run.runId}:{request_id:run.requestId};
 pickMotionStopping=conn.post('/api/pick-motion/stop',body,true).then(reply=>{
  if(run!==pickMotionRun)return false;
  if(reply.ok===true&&acceptPickMotion(run,reply))return true;
  pickMotionMessage=reply.message||'팔 작업 정지를 확인하지 못했습니다.';
  return false;
 }).finally(()=>{pickMotionStopping=null;renderWorkflows();});
 renderWorkflows();
 return pickMotionStopping;
}
function abandonPickMotion(){
 if(pickMotionRun&&['ready',...PICK_MOTION_ACTIVE].includes(pickMotionRun.phase))
  pickMotionMessage='연결이 끊겼습니다. 팔이 정지했는지 현장에서 확인하세요.';
 pickMotionRun=null;
 $('pickMotionSetup').checked=false;
}
async function pollPickMotion(){
 const run=pickMotionRun;
 if(!run||run.consumed||!['ready',...PICK_MOTION_ACTIVE].includes(run.phase)||pickMotionPolling
  ||document.hidden||!conn.isOpen||run.clientId!==conn.clientId)return;
 const params=new URLSearchParams(run.runId?{run_id:run.runId}:{request_id:run.requestId});
 const revision=run.revision;
 pickMotionPolling=true;
 try{
  const result=await conn.request('/api/pick-motion/status?'+params,{cache:'no-store',headers:{'X-Client-Id':run.clientId}});
  if(run!==pickMotionRun||revision!==run.revision||pickMotionCommand==='confirm')return;
  if(result?.response.ok&&acceptPickMotion(run,result.data)){
   if(run.phase==='ready'&&!run.confirmed){
    pickMotionMessage='같은 작업에서 팔레트 들기 확인을 받지 못했습니다.';
    stopPickMotion();
   }
  }else if(!pickMotionCommand&&run.stopRequested&&result?.response.status===404){
   run.phase='stopped';
  }else if(run.at&&Date.now()-run.at>2500){
   pickMotionMessage='팔 작업 상태를 다시 확인하고 있습니다.';
  }
 }catch{
  if(run===pickMotionRun&&run.at&&Date.now()-run.at>2500)pickMotionMessage='팔 작업 상태를 다시 확인하고 있습니다.';
 }finally{
  pickMotionPolling=false;
  renderWorkflows();
 }
}
function renderPickMotion(){
 const run=pickMotionRun,locked=pickMotionLocked(),ready=pickMotionReady(),issue=pickMotionStartIssue();
 $('pickMotionSetup').disabled=locked||ready||rackHandoffRun;
 $('pickMotionAcquire').disabled=!conn.isOpen||ownsControl()||arming||locked||rackHandoffRun||navRequested||canStopNavigation();
 $('pickMotionStart').disabled=!!issue;
 const confirmation=run?.phase==='picking'&&!run.confirmed&&!run.stopRequested;
 $('pickMotionConfirm').hidden=!confirmation;
 $('pickMotionConfirm').disabled=!confirmation||!!pickMotionCommand||!freshAge((Date.now()-run.at)/1000,2.5);
 $('pickMotionStop').disabled=!pickMotionBlocksBase()||!!pickMotionStopping;
 $('pickMotionNavSetup').disabled=!ready||!$('rackPalletHeld').checked||!currentRackHandoff()||rackHandoffStarting||rackHandoffRun;
 const phaseMessage={
  starting:'팔 작업을 준비하고 있습니다.',picking:'상자를 팔레트로 옮기고 있습니다.',lifting:'팔레트를 들고 있습니다.',
  ready:'팔레트 들기와 최종 관절 확인이 끝났습니다.',stopping:'팔 작업 정지를 확인하고 있습니다.',stopped:'팔 작업을 정지했습니다.',failed:'팔 작업을 완료하지 못했습니다.',
 };
 const message=pickMotionMessage||(confirmation?'상자가 팔레트에 놓인 것이 보이면 적재 확인을 누르세요.':run?.message||phaseMessage[run?.phase])||issue||'팔 작업을 시작할 수 있습니다.';
 if($('pickMotionState').textContent!==message)$('pickMotionState').textContent=message;
}
function resetRackHandoff(message){
 $('rackPalletHeld').checked=false;
 rackHandoffMessage=message;
}
function currentRackHandoff(){
 const approach=rackHandoffApproach;
 const map=savedMaps.find(item=>item.name===$('rackDemoMap').value);
 return approach&&map?.name===approach.mapName&&Number.isFinite(map.modified)&&map.modified===approach.modified?approach:null;
}
function rackHandoffHardwareIssue(snapshot){
 const arm=snapshot?.teleop_arm,pc=snapshot?.zmq_host;
 if(!freshAge(pc?.age,2.5)||pc.session!=='idle')return '팔 제어가 해제되고 로봇이 대기 상태가 될 때까지 기다리세요.';
 if(arm?.is_follower_present!==true||!freshAge(arm.follower_age,1.5)||!matchesPickArm(arm.follower?.robot_id))
  return '모션에 등록된 팔의 상태 신호를 기다리고 있습니다.';
 if(arm.is_session_active!==false||arm.leader?.is_relaying!==false||arm.follower.state!=='idle')
  return '팔 제어가 종료되고 운반 자세가 멈출 때까지 기다리세요.';
 if(!motorsMatch(snapshot,[1,2,3,4,5,6],true))
  return '팔 모터 6개의 토크 유지 상태를 확인할 수 없습니다.';
 return '';
}
function rackHandoffIssue(approach){
 if(!conn.isOpen||!freshAge((Date.now()-conn.lastHeardAt)/1000,1.2)||!status)return '최신 로봇 상태를 기다리고 있습니다.';
 if(!approach)return '자율주행에서 이 지도의 35cm 랙 목표를 확인하고 가져오세요.';
 if(!pickMotionReady())return '같은 작업에서 팔레트 들기 완료를 확인하세요.';
 if(nativeInfo?.features?.has_navigation!==true||nativeInfo.features.has_motor_msgs!==true||nativeInfo.is_read_only||status.estop?.is_latched!==false||status.mode==='navigation_blocked')
  return '로봇의 자율주행 준비 상태를 확인하세요.';
 const hardwareIssue=rackHandoffHardwareIssue(status);
 if(hardwareIssue)return hardwareIssue;
 if(!ownsControl()||!navigationIsLocalized(false)||status.processes?.navigation?.map!==approach.mapName||navRequested||navStopRequest)
  return '팔 동작을 마친 뒤 자율주행에서 이 지도의 주행 준비와 초기 위치 확인을 마치세요.';
 if(status.motor?.ready!==true||!['idle','succeeded','canceled','aborted','failed','rejected'].includes(status.navigation?.state))
  return 'Nav2 대기 및 모터 준비 상태를 확인하세요.';
 if(!stoppedOdom(status)||!freshAge(status.ages?.scan,.5))
  return 'LiDAR와 오도메트리로 로봇 정지를 확인할 때까지 기다리세요.';
 if(!rackDepartureAligned(status.pose.map,approach.goal))return '제자리에서 180° 회전하면 랙이 앞쪽에 오도록 출발 방향을 확인하세요.';
 if(!$('rackPalletHeld').checked)return '팔레트를 실제로 들고 있는지와 충돌 범위를 확인하세요.';
 return '';
}
function rackDepartureAligned(home,next){
 const delta=heading(home,next)-home.yaw-Math.PI;
 return Math.abs(Math.atan2(Math.sin(delta),Math.cos(delta)))<=Math.PI/4;
}
function renderRackHandoff(){
 renderPickMotion();
 const active=rackHandoffStarting||rackHandoffRun;
 const issue=active?'':rackHandoffIssue(currentRackHandoff());
 $('rackHandoffStart').disabled=active||mission.busy||!!issue;
 $('rackHandoffStop').disabled=!active||!ownsControl()||!!navStopRequest;
 $('rackPalletHeld').disabled=active||!pickMotionReady();
 $('rackHandoffState').textContent=rackHandoffStarting?'35cm 랙 경로를 다시 확인하고 있습니다.':rackHandoffRun?mission.summary:rackHandoffMessage||issue||'랙 이동을 시작할 수 있습니다.';
}
async function startRackHandoff(){
 if(tab!=='pick-place'||document.hidden||rackHandoffStarting||rackHandoffRun||mission.busy)return;
 const approach=currentRackHandoff(),issue=rackHandoffIssue(approach);
 if(issue){rackHandoffMessage=issue;renderWorkflows();return;}
 const client=conn.clientId,nav=navigationOverlay(),generation=startGeneration,run=pickMotionRun;
 rackHandoffStarting=true;
 renderWorkflows();
 try{
  const reply=await conn.post('/api/nav/preview',{points:[approach.goal]},true);
  if(generation!==startGeneration||tab!=='pick-place'||document.hidden||conn.clientId!==client||navigationOverlay()!==nav||currentRackHandoff()!==approach||run!==pickMotionRun)return;
  const readinessIssue=rackHandoffIssue(approach);
  if(readinessIssue)throw Error(readinessIssue);
  const endpoint=reply?.legs?.at(-1)?.at(-1);
  if(reply?.ok!==true||reply.map!==approach.mapName||!Number.isFinite(endpoint?.x)||!Number.isFinite(endpoint?.y)
   ||Math.hypot(endpoint.x-approach.goal.x,endpoint.y-approach.goal.y)>.025)
   throw Error(reply?.message||'35cm 고정 목표까지 안전한 경로를 확인하지 못했습니다.');
  const {goal,rackFace:face,reference,distanceCm,lidarOffset}=approach;
  run.consumed=true;
  rackHandoffRun=true;
  await mission.start({mode:'rack',points:[goal],rackReference:{face,reference,distanceCm,lidarOffset},validatedRoute:true},status);
 }catch(error){
  if(rackHandoffRun&&mission.busy)stopRackHandoff(error.message);
  else resetRackHandoff(error.message);
 }
 finally{rackHandoffStarting=false;renderWorkflows();}
}
function stopRackHandoff(reason,state='failed'){
 startGeneration++;
 mission.invalidate(reason,state);
 resetRackHandoff(reason);
 if(ownsControl()){
  // Wheel torque is independent of the arm torque holding the pallet.
  conn.post('/api/motor/power',{enabled:false}).then(result=>{
   if(!result?.ok)tell(result?.message||'바퀴 전원 OFF를 확인하지 못했습니다.');
  }).catch(error=>tell(error.message));
  stopNavigation().catch(error=>tell(error.message));
 }
}
function watchRackHandoff(snapshot){
 if(rackHandoffRun&&mission.busy&&!['canceling','await_stop'].includes(mission.state)){
  const issue=!ownsControl()?'제어권이 해제되어 랙 이동을 중단했습니다.':rackHandoffHardwareIssue(snapshot);
  if(issue)stopRackHandoff(issue);
 }
}
async function observeRackHandoff(snapshot){
 await mission.observe(snapshot);
 if(rackHandoffRun&&!mission.busy&&!rackHandoffStarting){
  rackHandoffRun=false;
  resetRackHandoff(mission.summary);
  subscribeCamera();
 }
}
$('mission').onchange=missionHelp;missionHelp();
const pickPlace=mountRackAlignmentPreview();
$('pickMotionAcquire').onclick=()=>prepareControl(false);
$('pickMotionStart').onclick=startPickMotion;
$('pickMotionConfirm').onclick=confirmPickMotion;
$('pickMotionStop').onclick=()=>stopPickMotion();
$('pickMotionNavSetup').onclick=()=>{
 const approach=currentRackHandoff();
 if(!approach||!pickMotionReady()||!$('rackPalletHeld').checked)return;
 selectMap(approach.mapName);
 $('navSetup').open=true;
 selectScreen('autonomy');
};
setInterval(pollPickMotion,750);
$('rackHandoffStart').onclick=startRackHandoff;
$('rackHandoffStop').onclick=()=>stopRackHandoff('랙 이동을 종료했습니다.','stopped');
$('rackDemoMap').addEventListener('change',()=>{resetRackHandoff('');renderWorkflows();});
for(const id of ['pickMotionSetup','rackPalletHeld'])$(id).onchange=()=>{rackHandoffMessage='';renderWorkflows();};
$('rackConfigureApproach').onclick=()=>{
 if(rackHandoffStarting||mission.busy)return tell('현재 운행 종료 후 접근 목표를 설정하세요.');
 selectMap($('rackDemoMap').value);
 if($('mission').value!=='rack'){$('mission').value='rack';missionHelp();}
 selectScreen('autonomy');
};
$('rackUseForPickPlace').onclick=()=>{
 const map=savedMaps.find(item=>item.name===$('navigationMap').value);
 if(!map||!pathAccepted?.rackFace||$('rackUseForPickPlace').disabled)return;
 const approach={modified:map.modified,goal:{...pathAccepted.goal},rackFace:{...pathAccepted.rackFace},reference:RACK_LIDAR_REFERENCE,distanceCm:RACK_LIDAR_DISTANCE_CM,lidarOffset:{...RACK_LIDAR_OFFSET}};
 if(!pickPlace.useApproach(map.name,approach))return;
 rackHandoffApproach={...approach,mapName:map.name};
 resetRackHandoff('');
 selectScreen('pick-place');
};

const cameraRoles=['top','left_wrist','right_wrist'];
const cameraImages={top:'camera',left_wrist:'cameraLeft',right_wrist:'cameraRight'};
const cameraURLs=new Map(),cameraTimes=new Map();
const compactCamera=matchMedia('(max-width: 759px)');
let mappingCameraVisible=false;
function cameraTile(role){return document.querySelector(`[data-camera="${role}"]`);}
function renderAuxCameras(){
 for(const [image,message,selector,shown] of [
  ['mappingCamera','mappingCameraState','mappingCameraSelect',tab==='maps'&&mappingCameraVisible],
  ['navCamera','navCameraState','cameraRole',tab==='auto'&&$('navCameraPanel').open],
  ['pickMotionCamera','pickMotionCameraState','pickMotionCameraSelect',tab==='pick-place'&&$('pickMotionCameraPanel').open],
 ]){
  const role=$(selector).value,url=cameraURLs.get(role),at=cameraTimes.get(role);
  const fresh=shown&&!document.hidden&&cameraEnabled&&url&&at&&Date.now()-at<=5000;
  const element=$(image);
  if(fresh&&element.getAttribute('src')!==url)element.src=url;
  if(!fresh)element.removeAttribute('src');
  element.hidden=!fresh;
  $(message).textContent=fresh?'':!conn.isOpen?'로봇 미연결':!cameraEnabled?'조종 탭에서 카메라 영상을 켜세요.':at?'선택 카메라 영상 지연':'선택 카메라 영상 대기';
 }
}
function clearCameras(message){
 for(const role of cameraRoles){const tile=cameraTile(role);const image=document.getElementById(cameraImages[role]);image.hidden=true;image.removeAttribute('src');tile.querySelector('.camera-placeholder').hidden=false;tile.querySelector('.camera-placeholder').textContent=message;tile.querySelector('.camera-status').textContent=message;const url=cameraURLs.get(role);if(url)URL.revokeObjectURL(url);}
 cameraURLs.clear();cameraTimes.clear();renderAuxCameras();
}
function syncChannels(){
 const role=$('cameraRole').value;
 const showAux=tab==='auto'&&$('navCameraPanel').open||tab==='maps'&&mappingCameraVisible;
 const roles=document.hidden||!cameraEnabled?[]:tab==='drive'?(compactCamera.matches?[role]:cameraRoles):showAux?[tab==='maps'?$('mappingCameraSelect').value:role]:
  tab==='pick-place'&&$('pickMotionCameraPanel').open?[$('pickMotionCameraSelect').value]:[];
 // Keep readiness and rotation feedback even when a different screen is visible.
 const channels=['scan','odom','motors'];
 const activeStates=['starting','running','external','stopping'];
 const navActive=activeStates.includes(status?.processes?.navigation?.state)||navRequested||mission.busy||rackHandoffRun;
 const mapsActive=activeStates.includes(status?.processes?.mapping?.state);
 const showNavigation=!document.hidden&&tab==='auto';
 if(navActive||mapsActive||showNavigation||(!document.hidden&&tab==='maps'))channels.push('map');
 if(navActive||showNavigation)channels.push('plan');
 if((!document.hidden&&tab==='pick-place')||rackHandoffRun||pickMotionLocked()||pickMotionReady())channels.push('arm');
 channels.push(...roles.map(name=>`camera/${name}`));
 if(channels.length!==conn.channels.length||channels.some((name,index)=>name!==conn.channels[index]))conn.subscribe(channels);
}
function subscribeCamera(){
 $('cameraBox').dataset.selectedCamera=$('cameraRole').value;
 $('deviceConfig').textContent=compactCamera.matches?'카메라 · 선택 영상':'카메라 · 3개 동시 보기';
 syncChannels();
 renderAuxCameras();
}
conn.on('status',syncChannels);
document.addEventListener('visibilitychange',()=>{
 if(document.hidden)clearCameras('화면이 숨겨져 영상 중지');
 else{loadDiagnostics();render();}
 subscribeCamera();
});
$('cameraRole').onchange=subscribeCamera;
$('mappingCameraSelect').onchange=subscribeCamera;
$('pickMotionCameraSelect').onchange=subscribeCamera;
compactCamera.addEventListener('change',subscribeCamera);
$('navCameraPanel').addEventListener('toggle',subscribeCamera);
$('pickMotionCameraPanel').addEventListener('toggle',subscribeCamera);
document.querySelectorAll('[data-mapping-view]').forEach(button=>button.onclick=()=>{
 mappingCameraVisible=button.dataset.mappingView==='both';
 $('mappingCameraView').hidden=!mappingCameraVisible;
 document.querySelectorAll('[data-mapping-view]').forEach(option=>option.setAttribute('aria-pressed',String(option===button)));
 subscribeCamera();window.dispatchEvent(new Event('resize'));
});
$('cameraToggle').onclick=()=>{cameraEnabled=!cameraEnabled;$('cameraBox').hidden=!cameraEnabled;$('cameraToggle').textContent=cameraEnabled?'영상 끄기':'영상 켜기';if(!cameraEnabled)clearCameras('영상 꺼짐');subscribeCamera();};
conn.on('link',state=>{if(state==='open')subscribeCamera();else clearCameras('로봇 미연결');});
conn.on('camera',({camera,blob})=>{
 if(document.hidden||!cameraEnabled||!conn.channels.includes('camera/'+camera))return;
 const tile=cameraTile(camera),img=document.getElementById(cameraImages[camera]);const previous=cameraURLs.get(camera),url=URL.createObjectURL(blob);
 cameraURLs.set(camera,url);cameraTimes.set(camera,Date.now());img.src=url;img.hidden=false;tile.querySelector('.camera-placeholder').hidden=true;tile.querySelector('.camera-status').textContent='수신 중';if(previous)URL.revokeObjectURL(previous);
 if((tab==='maps'&&mappingCameraVisible&&camera===$('mappingCameraSelect').value)
  ||(tab==='pick-place'&&$('pickMotionCameraPanel').open&&camera===$('pickMotionCameraSelect').value)
  ||(tab==='auto'&&$('navCameraPanel').open&&camera===$('cameraRole').value))renderAuxCameras();
});
setInterval(()=>{renderFieldStatus();for(const role of cameraRoles){const at=cameraTimes.get(role);if(at&&Date.now()-at>5000){const tile=cameraTile(role);document.getElementById(cameraImages[role]).hidden=true;tile.querySelector('.camera-placeholder').hidden=false;tile.querySelector('.camera-placeholder').textContent='영상 수신 지연';tile.querySelector('.camera-status').textContent='수신 지연';}}renderAuxCameras();},1000);
subscribeCamera();render();
