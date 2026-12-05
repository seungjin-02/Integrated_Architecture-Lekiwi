// The system screen reads the journal only on entry, reconnect or explicit refresh.
const stages={
 'command.result':'제어 명령','navigation.result':'Nav2 목표','safety.estop':'비상 정지',
 'process.bringup':'로봇 실행','process.mapping':'지도 작성','process.navigation':'Nav2 실행',
 'sensor.scan':'LiDAR','sensor.odom':'오도메트리','native.warning':'엔진 경고',
 'native.error':'엔진 오류','system.sample':'시스템 상태',
};
const outcomes={
 rejected:'거절',error:'오류',failed:'실패',aborted:'중단',canceled:'취소',latched:'작동',
 observed:'감지',stale:'수신 지연',unobserved:'수신 미확인',stopped:'종료',
};
const reasons={not_operator:'제어권 없음',read_only:'읽기 전용',bad_request:'잘못된 요청',
 conflict:'상태 충돌',unavailable:'사용 불가',not_found:'대상 없음',timeout:'시간 초과'};

export function connectOperations(conn,isVisible){
 const el=id=>document.getElementById(id);
 const list=el('recentFaults'), state=el('operationsState'), loss=el('operationsLoss');
 let revision=0;
 const clear=()=>{
  list.replaceChildren();
  loss.hidden=true;
  el('operationsExport').hidden=true;
 };
 function render(data){
  clear();
  if(typeof data?.enabled!=='boolean'||typeof data?.running!=='boolean'||!Array.isArray(data?.recent)){
   state.textContent='운영 기록을 조회할 수 없습니다.';
   return;
  }
  if(!data.enabled){state.textContent='운영 기록이 꺼져 있습니다.';return;}
  const problems=[data.dropped>0?'유실 '+data.dropped+'건':'',data.write_failures>0?'저장 실패 '+data.write_failures+'회':'',data.error?'기록 장치 오류':''].filter(Boolean);
  loss.hidden=!problems.length;
  loss.textContent=problems.join(' · ');
  const rows=data.recent.slice(0,3);
  const sampleTime=Date.parse(data.last_observed_at);
  const when=Number.isFinite(sampleTime)?' · 마지막 관측 '+new Date(sampleTime).toLocaleTimeString('ko-KR'):'';
  state.textContent=(data.running?'기록 중':'기록 중지')+' · '+(rows.length?'최근 경고·오류 '+rows.length+'건':'최근 장애 없음')+when;
  el('operationsExport').hidden=false;
  for(const row of rows){
   const li=document.createElement('li');
   const stage=stages[row?.stage]??'운영 이벤트', outcome=outcomes[row?.outcome]??'기록됨';
   const info=[stage+' · '+outcome];
   if(reasons[row?.reason_code])info.push(reasons[row.reason_code]);
   const payload=row?.payload;
   if(payload?.is_undervoltage_now===true)info.push('저전압 감지');
   if(payload?.is_throttled_now===true)info.push('스로틀링 감지');
   if(Number.isFinite(payload?.cpu_temp))info.push('CPU '+payload.cpu_temp+' °C');
   if(typeof payload?.route==='string')info.push(payload.route);
   const time=Date.parse(row?.occurred_at);
   if(Number.isFinite(time))info.push(new Date(time).toLocaleString('ko-KR'));
   li.textContent=info.join(' · ');
   list.append(li);
  }
 }
 async function update(){
  const epoch=++revision;
  clear();
  const canRead=isVisible()&&!document.hidden&&conn.isOpen;
  el('operationsRefresh').disabled=!canRead;
  state.textContent=canRead?'운영 기록 조회 중':conn.isOpen?'조회 대기':'연결 후 조회할 수 있습니다.';
  if(!canRead)return;
  const client=conn.clientId;
  el('operationsRefresh').disabled=true;
  let data=null;
  try{
   const reply=await conn.request('/api/mobile/operations',{cache:'no-store',headers:{'X-Client-Id':client}});
   if(reply?.response.ok)data=reply.data;
  }catch{/* Disconnected and unavailable readers use the same read-only fallback. */}
  if(epoch!==revision||client!==conn.clientId||!conn.isOpen||!isVisible()||document.hidden)return;
  render(data);
  el('operationsRefresh').disabled=false;
 }
 el('operationsRefresh').onclick=update;
 conn.on('link',update);
 document.addEventListener('visibilitychange',update);
 return update;
}
