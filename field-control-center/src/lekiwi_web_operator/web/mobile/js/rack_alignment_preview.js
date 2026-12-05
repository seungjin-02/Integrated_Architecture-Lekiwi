import {rackTargetFromLidar,RACK_LIDAR_REFERENCE,RACK_LIDAR_DISTANCE_CM} from './rack_approach_geometry.js?v=fixed-lidar35-1';

// Legacy front-edge gaps cannot be reinterpreted as LiDAR-origin distances.
export function validRackApproach(approach) {
  if(!approach||approach.reference!==RACK_LIDAR_REFERENCE||approach.distanceCm!==RACK_LIDAR_DISTANCE_CM
    ||Object.hasOwn(approach,'gap')||Object.hasOwn(approach,'envelopeCm'))return false;
  try {
    const expected=rackTargetFromLidar(approach.rackFace,approach.lidarOffset),goal=approach.goal;
    return goal&&['x','y','yaw'].every(k=>Number.isFinite(goal[k]))
      &&Math.hypot(expected.x-goal.x,expected.y-goal.y)<1e-6
      &&Math.abs(Math.atan2(Math.sin(expected.yaw-goal.yaw),Math.cos(expected.yaw-goal.yaw)))<1e-6;
  } catch {return false;}
}

const axes = [
  {id: 'alignmentYaw', unit: '°', step: 2, positive: '왼쪽 회전', negative: '오른쪽 회전'},
  {id: 'alignmentSide', unit: 'cm', step: 1, positive: '왼쪽 이동', negative: '오른쪽 이동'},
  {id: 'alignmentDepth', unit: 'cm', step: 1, positive: '앞으로 이동', negative: '뒤로 이동'},
];
const initialErrors = [-8, 3, 5];
const phaseMessages = [
  '상자를 집어 팔레트에 담는 중',
  '팔레트를 들어 파지 상태를 확인하는 중',
  '운반 자세에서 180° 회전 중',
  'Nav2가 랙 앞 대기점으로 이동 중',
  'ArUco로 베이스 자세를 맞추는 중',
  '베이스 정지 확인 · 팔레트 삽입, 놓기, 후퇴 중',
];
const alignmentPhase = 4;

export function mountRackAlignmentPreview() {
  const element = id => document.getElementById(id);
  const map = element('rackDemoMap');
  const approachText = element('rackDemoApproach');
  const configure = element('rackConfigureApproach');
  const marker = element('alignmentMarker');
  const start = element('alignmentStart');
  const stop = element('alignmentStop');
  const status = element('alignmentStatus');
  const reset = element('alignmentReset');
  const demoStart = element('rackDemoStart');
  const demoStop = element('rackDemoStop');
  const floor = element('rackDemoFloor');
  const scenario = element('rackDemoScenario');
  const demoStatus = element('rackDemoStatus');
  const steps = [...element('rackDemoSteps').children];
  let errors = [...initialErrors];
  let timer = null;
  let stableSamples = 0;
  let demoTimer = null;
  let phase = 0;
  let demoRunning = false;
  const approaches = new Map();
  let activeApproach = null;

  function selectedApproach() {
    const approach = approaches.get(map.value);
    return approach?.modified === map.selectedOptions[0]?.dataset.modified ? approach : null;
  }

  function render() {
    axes.forEach(({id, unit}, index) => {
      element(id).textContent = marker.checked ? `${errors[index]}${unit}` : '—';
    });
    start.disabled = demoRunning || timer !== null || !marker.checked || stableSamples >= 3;
    stop.disabled = demoRunning || timer === null;
    reset.disabled = demoRunning;
    demoStart.disabled = demoRunning || timer !== null || !selectedApproach();
    demoStop.disabled = !demoRunning;
    scenario.disabled = demoRunning;
    floor.disabled = demoRunning;
    map.disabled = demoRunning || !map.value;
    configure.disabled = demoRunning || !map.value;
  }

  function end(message) {
    clearInterval(timer);
    timer = null;
    status.textContent = message;
    render();
  }

  function tick() {
    const index = errors.findIndex(error => error !== 0);
    if (index === -1) {
      stableSamples += 1;
      if (stableSamples === 3) {
        end('가상 정렬 완료 · 적재 시작 조건 충족');
        if (demoRunning) completePhase();
      }
      else status.textContent = `기준 자세 확인 중 (${stableSamples}/3)`;
      return;
    }
    const axis = axes[index];
    const error = errors[index];
    const amount = Math.min(Math.abs(error), axis.step);
    errors[index] -= Math.sign(error) * amount;
    status.textContent = `${error > 0 ? axis.positive : axis.negative} ${amount}${axis.unit} · 가상 마커 재측정`;
    render();
  }

  function markPhase(index, state, label) {
    steps[index].dataset.state = state;
    steps[index].lastElementChild.textContent = label;
  }

  function finishDemo(message, failed = false) {
    clearTimeout(demoTimer);
    demoRunning = false;
    if (failed) {
      markPhase(phase, 'stopped', '중단');
      if (phase === alignmentPhase) end(message);
    }
    demoStatus.textContent = message;
    render();
  }

  function completePhase() {
    markPhase(phase, 'done', '완료');
    phase += 1;
    if (phase === steps.length) finishDemo(`시연 완료 · 랙 ${floor.value}층 적재 및 팔 후퇴 확인`);
    else runPhase();
  }

  function runPhase() {
    markPhase(phase, 'active', '진행 중');
    demoStatus.textContent = phase === 3
      ? `Nav2 시연 · ${activeApproach.label}의 랙 앞 목표로 이동 중`
      : phase === steps.length - 1
      ? `랙 ${floor.value}층 · ${phaseMessages[phase]}`
      : phaseMessages[phase];
    if (phase === alignmentPhase) {
      if (!marker.checked) {
        finishDemo('가상 마커를 찾지 못해 적재 보류', true);
        return;
      }
      startAlignment();
      if (scenario.value === 'marker') {
        demoTimer = setTimeout(() => {
          marker.checked = false;
          finishDemo(`가상 마커 유실 · ${floor.value}층 적재 보류`, true);
        }, 800);
      }
      return;
    }

    // The preview supplies mock completion results for the physical stages.
    demoTimer = setTimeout(() => {
      if (phase === 1 && scenario.value === 'grasp') {
        finishDemo('가상 팔레트 파지 실패 · 회전과 Nav2 이동 보류', true);
      } else {
        completePhase();
      }
    }, 950);
  }

  function startAlignment() {
    stableSamples = 0;
    timer = setInterval(tick, 350);
    status.textContent = '가상 마커 오차 확인 중';
    render();
  }

  demoStart.addEventListener('click', () => {
    if (demoStart.disabled) return;
    activeApproach = {...selectedApproach(), label: map.selectedOptions[0].textContent};
    demoRunning = true;
    phase = 0;
    stableSamples = 0;
    errors = [...initialErrors];
    marker.checked = true;
    status.textContent = 'Nav2 대기점 도착 후 정렬합니다.';
    steps.forEach((_, index) => markPhase(index, 'waiting', '대기'));
    runPhase();
    render();
  });
  demoStop.addEventListener('click', () => finishDemo('전체 시연 중지', true));
  function resetDemo() {
    steps.forEach((_, index) => markPhase(index, 'waiting', '대기'));
    demoStatus.textContent = '시연 대기';
  }
  floor.addEventListener('change', () => {
    element('rackDemoTarget').textContent = `${floor.value}층 삽입 · 놓기 · 후퇴`;
    resetDemo();
  });
  function updateApproach() {
    const approach = selectedApproach();
    approachText.textContent = approach
      ? `랙 앞 목표 가져옴 · X ${approach.goal.x.toFixed(2)} m · Y ${approach.goal.y.toFixed(2)} m · LiDAR 원점↔랙 앞면 35 cm 고정`
      : map.value ? '이 지도의 랙 접근 경로를 자율주행에서 확인한 뒤 가져오세요.' : '지도 관리에서 먼저 지도를 저장하세요.';
    render();
  }
  map.addEventListener('change', () => { resetDemo(); updateApproach(); });

  start.addEventListener('click', () => {
    if (start.disabled) return;
    startAlignment();
  });
  stop.addEventListener('click', () => end('가상 정렬 중지'));
  marker.addEventListener('change', () => {
    if (demoRunning) {
      if (!marker.checked && phase >= alignmentPhase) finishDemo(`가상 마커 유실 · ${floor.value}층 적재 보류`, true);
      else render();
      return;
    }
    stableSamples = 0;
    end(marker.checked ? '가상 마커 감지 · 정렬 시작 가능' : '가상 마커 유실 · 적재 보류');
  });
  reset.addEventListener('click', () => {
    errors = [...initialErrors];
    stableSamples = 0;
    marker.checked = true;
    end('가상 정렬 대기');
  });
  end('가상 정렬 대기');
  updateApproach();
  return {
    setMaps(maps, preferred) {
      const previous = map.value;
      map.replaceChildren(...maps.map(({name, label, modified}) => {
        const option = new Option(label, name);
        option.dataset.modified = String(modified ?? '');
        return option;
      }));
      if (maps.some(item => item.name === previous)) map.value = previous;
      else if (maps.some(item => item.name === preferred)) map.value = preferred;
      for (const [name, approach] of approaches) {
        if (!maps.some(item => item.name === name && String(item.modified ?? '') === approach.modified)) approaches.delete(name);
      }
      updateApproach();
    },
    useApproach(name, approach) {
      if(!validRackApproach(approach)) {
        approaches.delete(name);
        updateApproach();
        approachText.textContent='기존 간격 목표는 사용할 수 없습니다. LiDAR 원점 기준 35cm 랙 목표를 다시 확인하세요.';
        return false;
      }
      const {modified,goal,rackFace,reference,distanceCm,lidarOffset}=approach;
      approaches.set(name, {modified:String(modified??''),goal:{...goal},rackFace:{...rackFace},
        reference,distanceCm,lidarOffset:{...lidarOffset}});
      if (!demoRunning) {
        map.value = name;
        resetDemo();
      }
      updateApproach();
      return true;
    },
  };
}
