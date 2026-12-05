// 지도 canvas: 지도 PNG · 1 m 격자 · 경로 · 목표 · 스캔 · 로봇, 끌어서 이동 · 휠 · 핀치 확대, 위치 도구.
// 지도 작성 · 자율 주행 화면이 함께 쓴다 (SPEC §11).
// 좌표: 지도 픽셀 (u, v) ↔ 월드 x = ox + (u + 0.5)·res, y = oy + (H − v − 0.5)·res (png 첫 줄이 +y 끝).

import { isNum, refs } from '../format.js';
import { drawRobot, observeCanvas, themeColors } from './canvas.js';

const MIN_SCALE = 2;          // [px/m]
const MAX_SCALE = 400;        // [px/m]
const MAP_EDGE_GAP = 16;      // [px] 지도 맞춤 시 관측 영역 둘레의 여백
const ARM = null;
const ROBOT_VIEW = 5;         // [m] '로봇에 맞춤' 때 화면 짧은 변에 담는 거리
const GRID_MIN_SCALE = 8;     // [px/m] 이보다 작게 보면 격자가 너무 촘촘해 생략
const DRAG_MIN_PX = 8;        // 이보다 짧게 끌면 기본 방향을 유지한다
const PLACEMENT_SCALE = 100;  // [px/m] 위치 지정 시 1px당 최대 약 1cm
const WAYPOINT_HIT_PX = 20;   // 터치로 경유점을 잡을 수 있는 반경
const TOOLS = [['pan', '이동'], ['initial', '초기 위치'], ['goal', '목표']];

function rgb(hex) {
	const value = Number.parseInt(hex.replace('#', ''), 16);
	return [value >> 16 & 255, value >> 8 & 255, value & 255];
}

function isPoint(point) {
	return isNum(point?.x) && isNum(point?.y);
}

function isPose(pose) {
	return isPoint(pose) && isNum(pose.yaw);
}

function angleDistance(from, to) {
	const delta = to - from;
	return Math.abs(Math.atan2(Math.sin(delta), Math.cos(delta)));
}

function isMapInfo(info) {
	return isNum(info?.width) && info.width > 0 && isNum(info.height) && info.height > 0
		&& isNum(info.resolution) && info.resolution > 0
		&& isNum(info.origin?.x) && isNum(info.origin?.y);
}

/** Convert the engine's grayscale occupancy PNG into display layers. */
function tint(image, colors) {
	const canvas = document.createElement('canvas');
	const {naturalWidth: width, naturalHeight: height} = image;
	canvas.width = width;
	canvas.height = height;
	const g = canvas.getContext('2d');
	g.drawImage(image, 0, 0);
	const pixels = g.getImageData(0, 0, width, height);
	const data = pixels.data;
	const [free, occupied, uncertain] = colors.map(rgb);
	// Preserve the contrast of occupied cells while keeping the probability gradient.
	const palette = Array.from({ length: 256 }, (_, shade) => {
		const [from, to, t] = shade <= 155
			? [occupied, uncertain, (shade / 155) ** 1.65]
			: [uncertain, free, Math.min(1, (shade - 155) / 99)];
		return from.map((channel, i) => Math.round(channel + (to[i] - channel) * t));
	});
	const columns = new Uint32Array(width), rows = new Uint32Array(height);
	let knownCount = 0;
	for (let i = 0; i < data.length; i += 4) {
		const shade = data[i];
		if (shade === 205) { // Reserved unknown shade in the engine's PNG codec.
			data[i + 3] = 0;
			continue;
		}
		const known = shade >= 190 || shade <= 89;
		const color = palette[shade];
		data[i] = color[0];
		data[i + 1] = color[1];
		data[i + 2] = color[2];
		if (known) {
			const pixel = i / 4;
			const x = pixel % width, y = Math.floor(pixel / width);
			columns[x]++; rows[y]++; knownCount++;
		}
	}
	g.putImageData(pixels, 0, 0);
	const fitLimits = counts => {
		let sum = 0, first;
		for (let i = 0; i < counts.length; i++) {
			sum += counts[i];
			if (first === undefined && sum > knownCount * .012) first = i / counts.length;
			if (sum >= knownCount * .988) return [first, (i + 1) / counts.length];
		}
		return [0, 1];
	};
	const [left, right] = knownCount ? fitLimits(columns) : [0, 1];
	const [top, bottom] = knownCount ? fitLimits(rows) : [0, 1];
	const bounds = [left, top, right, bottom];
	return { canvas, bounds };
}

/**
 * @param {HTMLElement} root 그릴 곳 (.well).
 * @param {((tool: string, pose: {x: number, y: number, yaw: number}) => void) | null} onPose
 *     위치 도구('initial' · 'goal')를 놓았을 때. null 이면 도구 없이 보기만 한다.
 */
export function createMapView(root, onPose = null, {
	fitWithoutZoomIn = false, autoFitObserved = false, compactRobot = false, showTrail = true,
	onWaypointMove = null, precisionPlacement = false, zoomControls = precisionPlacement,
} = {}) {
	root.classList.add('map-view');
	const toolButtons = TOOLS.map(([tool, label]) => `
		<button type="button" data-tool="${tool}" aria-pressed="${tool === 'pan'}">
			${label}
		</button>`).join('');
	const toolBar = onPose
		? `<div class="seg seg-float" role="group" aria-label="지도 도구">${toolButtons}</div>`
		: '<span></span>';
	root.innerHTML = `
		<canvas data-tool="pan" aria-label="지도. 끌어서 옮기고 휠이나 두 손가락으로 확대합니다"></canvas>
		<div class="map-bar">
			${toolBar}
			<div class="map-view-actions">
				<button type="button" data-k="overview">지도 맞춤</button>
				<button type="button" data-k="fit">로봇에 맞춤</button>
				<button type="button" data-k="follow" aria-pressed="false">로봇 따라가기</button>
				${zoomControls ? '<button type="button" data-k="zoomOut" aria-label="지도 축소">−</button><button type="button" data-k="zoomIn" aria-label="지도 확대">+</button>' : ''}
			</div>
		</div>
		<ul class="map-legend" aria-label="지도 범례">
			<li><i class="legend-free"></i>빈 공간</li><li><i class="legend-wall"></i>장애물</li>
			<li><i class="legend-scan"></i>LiDAR</li>${showTrail ? '<li><i class="legend-trail"></i>이동 궤적</li>' : ''}
		</ul>
		<p class="map-follow-status" data-k="followState" role="status" hidden></p>
		<p class="map-tracking-status" data-k="trackingState" role="status" hidden>지도 위치가 크게 보정되어 이동 궤적을 나눠 표시했습니다.</p>
		<p class="map-position" data-k="position">현재 위치 · 지도 좌표 수신 대기</p>
		${precisionPlacement ? `<div data-k="placement" hidden>
			<p class="map-position" data-k="placementText" role="status"></p>
			<div class="row" role="group" aria-label="위치와 방향 미세 조정">
				<button type="button" data-adjust="left" aria-label="왼쪽으로 1cm">←</button>
				<button type="button" data-adjust="right" aria-label="오른쪽으로 1cm">→</button>
				<button type="button" data-adjust="up" aria-label="위로 1cm">↑</button>
				<button type="button" data-adjust="down" aria-label="아래로 1cm">↓</button>
				<button type="button" data-adjust="ccw" aria-label="반시계 방향 5도">↶ 5°</button>
				<button type="button" data-adjust="cw" aria-label="시계 방향 5도">↷ 5°</button>
				<button type="button" data-k="applyPlacement">위치 적용</button>
				<button type="button" data-k="cancelPlacement">취소</button>
			</div></div>` : ''}
		<p class="canvas-empty" data-k="empty">지도를 기다리는 중입니다</p>`;
	const k = refs(root);
	const canvas = root.querySelector('canvas');
	const view = { cx: 0, cy: 0, scale: 40 };
	const pointers = new Map();   // 이동 · 핀치: pointerId → [x, y]
	let width = 0;
	let height = 0;
	let map = null;               // { info, image, tinted, tintKey }
	let mapMessage = null;        // 마지막으로 받은 map 메시지 (읽는 중이어도)
	let loadToken = 0;
	let isFitted = false;
	let autoFit = autoFitObserved;
	let robot = null;
	let trail = [];
	let lastTrailAt = 0;
	let trailSample = null;
	let following = false;
	let scan = null;              // { points, pose } pose = 그 스캔을 받았을 때 로봇 자세 (map)
	let plan = null;
	let preview = null;
	let waypoints = [];
	let goal = null;
	let goalMargin = null;
	let tool = 'pan';
	let isToolsEnabled = false;
	let drag = null;
	let draft = null;
	let isQueued = false;
	const { g, stop } = observeCanvas(canvas, (w, h) => {
		width = w;
		height = h;
		if (!isFitted || (autoFit && !following)) fitMap();
		queue();
	});

	const toScreen = (x, y) => [
		width / 2 + (x - view.cx) * view.scale,
		height / 2 - (y - view.cy) * view.scale,
	];
	const toWorld = (sx, sy) => [
		view.cx + (sx - width / 2) / view.scale,
		view.cy - (sy - height / 2) / view.scale,
	];
	const clampScale = (scale) => Math.min(Math.max(scale, MIN_SCALE), MAX_SCALE);

	function queue() {
		if (isQueued) return;
		isQueued = true;
		requestAnimationFrame(draw);
	}

	function fitMap(zoomInOnly = false) {
		if (!map || !width || !height) return;
		const { width: w, height: h, resolution: res, origin } = map.info;
		const [left, top, right, bottom] = map.tinted.bounds;
		const yaw = origin.yaw || 0, c = Math.cos(yaw), s = Math.sin(yaw);
		const corners = [[left, top], [right, top], [left, bottom], [right, bottom]].map(([u, v]) => {
			const x = u * w * res, y = (1 - v) * h * res;
			return [origin.x + c * x - s * y, origin.y + s * x + c * y];
		});
		const xs = corners.map(([x]) => x), ys = corners.map(([, y]) => y);
		const xMin = Math.min(...xs), xMax = Math.max(...xs), yMin = Math.min(...ys), yMax = Math.max(...ys);
		const availableWidth = Math.max(1, width - 2 * MAP_EDGE_GAP);
		const availableHeight = Math.max(1, height - 2 * MAP_EDGE_GAP);
		const scale = clampScale(Math.min(
			availableWidth / Math.max(res, xMax - xMin),
			availableHeight / Math.max(res, yMax - yMin),
		));
		if (zoomInOnly && scale <= view.scale) return;
		const cx = (xMin + xMax) / 2, cy = (yMin + yMax) / 2;
		if (!isFitted || Math.abs(scale / view.scale - 1) > .06 ||
			Math.hypot(cx - view.cx, cy - view.cy) * scale > MAP_EDGE_GAP / 2) {
			view.scale = scale;
			view.cx = cx;
			view.cy = cy;
		}
		isFitted = true;
	}

	function renderFollowState() {
		k.follow.textContent = following ? '따라가기 끄기' : '로봇 따라가기';
		k.followState.hidden = !following;
		const hint = robot ? '따라가는 중 · 화면 중앙이 로봇을 따라갑니다'
			: '따라가기 켜짐 · 지도에서 로봇 위치를 확인하는 중';
		if (k.followState.textContent !== hint) k.followState.textContent = hint;
	}

	function setFollowing(enabled) {
		following = enabled;
		if (enabled) autoFit = false;
		k.follow.setAttribute('aria-pressed', String(enabled));
		renderFollowState();
		if (enabled && robot) { view.cx = robot.x; view.cy = robot.y; }
		queue();
	}

	function fitRobot() {
		autoFit = false;
		if (robot) {
			if (!precisionPlacement) {
				const robotScale = clampScale(Math.min(width, height) / ROBOT_VIEW);
				view.scale = fitWithoutZoomIn ? Math.min(view.scale, robotScale) : robotScale;
			} else if (view.scale < PLACEMENT_SCALE) {
				fitMap(true);
			}
			view.cx = robot.x;
			view.cy = robot.y;
		} else {
			fitMap();
		}
		queue();
	}

	function zoomAt(sx, sy, factor) {
		autoFit = false;
		const [wx, wy] = toWorld(sx, sy);
		view.scale = clampScale(view.scale * factor);
		view.cx = wx - (sx - width / 2) / view.scale;
		view.cy = wy + (sy - height / 2) / view.scale;
	}

	function setTool(next) {
		tool = next;
		canvas.dataset.tool = tool;
		for (const button of root.querySelectorAll('button[data-tool]')) {
			button.setAttribute('aria-pressed', String(button.dataset.tool === tool));
		}
	}

	function updateDraft(value) {
		draft = value;
		if (k.placement) {
			k.placement.hidden = !draft;
			if (draft) {
				const {x,y,yaw,tool: usedTool} = draft;
				const label = usedTool === 'initial' ? '초기 위치' : '목표 위치';
				k.applyPlacement.textContent = usedTool === 'initial' ? '초기 위치 적용' : '목표 선택';
				const degrees = Math.round((yaw * 180 / Math.PI + 360) % 360);
				k.placementText.textContent = `${label} · X ${x.toFixed(2)}m · Y ${y.toFixed(2)}m · ${degrees}°`;
			}
		}
		queue();
	}

	function drawGrid(color) {
		if (view.scale < GRID_MIN_SCALE) return;
		const [left, top] = toWorld(0, 0);
		const [right, bottom] = toWorld(width, height);
		g.beginPath();
		for (let x = Math.ceil(left); x <= right; x += 1) {
			const sx = Math.round(toScreen(x, 0)[0]) + 0.5;
			g.moveTo(sx, 0);
			g.lineTo(sx, height);
		}
		for (let y = Math.ceil(bottom); y <= top; y += 1) {
			const sy = Math.round(toScreen(0, y)[1]) + 0.5;
			g.moveTo(0, sy);
			g.lineTo(width, sy);
		}
		g.lineWidth = 1;
		g.strokeStyle = color;
		g.stroke();
	}

	function drawPath(points, color, dashed = false) {
		g.save();
		if (dashed) g.setLineDash([7, 5]);
		g.beginPath();
		let start = true;
		for (let i = 0; i + 1 < points.length; i += 2) {
			if (points[i] === null) { start = true; continue; }
			const [sx, sy] = toScreen(points[i], points[i + 1]);
			if (start) { g.moveTo(sx, sy); start = false; }
			else g.lineTo(sx, sy);
		}
		g.lineWidth = 3;
		g.lineJoin = 'round';
		g.lineCap = 'round';
		g.strokeStyle = color;
		g.stroke();
		g.restore();
	}

	function drawWaypoints(color) {
		if (!waypoints.length) return;
		g.save();
		g.textAlign = 'center';
		g.textBaseline = 'middle';
		g.font = '600 11px system-ui, sans-serif';
		waypoints.forEach((point, index) => {
			const { x, y } = drag?.waypointIndex === index ? drag : point;
			const [sx, sy] = toScreen(x, y);
			g.beginPath();
			g.arc(sx, sy, 9, 0, Math.PI * 2);
			g.fillStyle = '#181f2a';
			g.fill();
			g.strokeStyle = color;
			g.lineWidth = 2;
			g.stroke();
			g.fillStyle = '#ffffff';
			g.fillText(String(index + 1), sx, sy);
		});
		g.restore();
	}

	/** 위치 + 방향 화살표 (목표 · 도구로 끄는 중인 자세). 방향이 없으면 (자동 주행 목표) 고리. */
	function drawPose(pose, color, size = 1) {
		const [sx, sy] = toScreen(pose.x, pose.y);
		g.save();
		g.translate(sx, sy);
		g.scale(size, size);
		g.fillStyle = color;
		g.strokeStyle = color;
		g.lineWidth = 3;
		g.beginPath();
		g.arc(0, 0, 5, 0, Math.PI * 2);
		g.fill();
		g.beginPath();
		if (isNum(pose.yaw)) {
			g.rotate(-pose.yaw);   // 화면 y 가 아래로 커서 부호가 바뀐다
			g.moveTo(0, 0);
			g.lineTo(26, 0);
			g.stroke();
			g.beginPath();
			g.moveTo(36, 0);
			g.lineTo(24, -7);
			g.lineTo(24, 7);
			g.closePath();
			g.fill();
		} else {
			g.arc(0, 0, 12, 0, Math.PI * 2);
			g.stroke();
		}
		g.restore();
	}

	/** base_footprint 스캔 점을 스캔을 받을 때 서버가 알던 로봇 자세(map, tf2_echo 0.1 s 값)로 옮겨 찍는다. */
	function drawScan(color) {
		const { points, pose } = scan;
		const cos = Math.cos(pose.yaw);
		const sin = Math.sin(pose.yaw);
		g.fillStyle = color;
		for (let i = 0; i + 1 < points.length; i += 2) {
			const x = pose.x + cos * points[i] - sin * points[i + 1];
			const y = pose.y + sin * points[i] + cos * points[i + 1];
			const [sx, sy] = toScreen(x, y);
			g.fillRect(sx - 1.5, sy - 1.5, 3, 3);
		}
	}

	function drawRobotPosition(color) {
		const [x, y] = toScreen(robot.x, robot.y);
		if (x < 0 || x > width || y < 0 || y > height) return;
		const radius = compactRobot ? 6 : 9;
		g.save();
		g.beginPath();
		g.arc(x, y, radius + 2, 0, Math.PI * 2);
		g.fillStyle = '#181f2acc';
		g.fill();
		g.strokeStyle = color;
		g.lineWidth = 2;
		g.stroke();
		drawRobot(g, x, y, radius, -robot.yaw, color, ARM);
		g.font = '600 12px system-ui, sans-serif';
		const label = '현재 위치';
		const labelWidth = g.measureText(label).width + 14;
		const left = Math.max(4, Math.min(width - labelWidth - 4, x + radius + 8));
		const top = Math.max(4, Math.min(height - 24, y - radius - 13));
		g.fillStyle = '#181f2a';
		g.fillRect(left, top, labelWidth, 21);
		g.fillStyle = '#f2eaff';
		g.textBaseline = 'middle';
		g.fillText(label, left + 7, top + 10.5);
		g.restore();
	}

	function draw() {
		isQueued = false;
		g.clearRect(0, 0, width, height);
		if (!width || !height) return;
		const color = themeColors(root);
		if (map) {
			const { width: w, height: h, resolution: res, origin } = map.info;
			const [left, bottom] = toScreen(origin.x, origin.y);
			g.save();
			g.translate(left, bottom);
			g.rotate(-(origin.yaw || 0));
			g.imageSmoothingEnabled = res * view.scale * (canvas.width / width) < 1;
			g.drawImage(map.tinted.canvas, 0, -h * res * view.scale, w * res * view.scale, h * res * view.scale);
			g.restore();
		}
		drawGrid(color('--grid'));
		if (plan) drawPath(plan, color('--map-plan'));
		else if (preview) drawPath(preview, color('--ok'), true);
		if (showTrail && trail.length > 2) drawPath(trail, color('--map-trail'));
		if (goal && goalMargin > 0) {
			const [x, y] = toScreen(goal.x, goal.y);
			g.save();
			g.beginPath();
			g.arc(x, y, goalMargin * view.scale, 0, Math.PI * 2);
			g.setLineDash([4, 4]);
			g.strokeStyle = color('--ok');
			g.globalAlpha = .65;
			g.stroke();
			g.restore();
		}
		if (goal) drawPose(goal, color(goalMargin === 0 ? '--warn' : '--ok'));
		if (draft) drawPose(draft, color(draft.tool === 'initial' ? '--warn' : '--ok'), .58);
		if (robot && scan) drawScan(color('--scan'));   // 로봇을 그리지 않을 때(꺼짐)는 스캔도 숨긴다
		if (robot) drawRobotPosition(color('--map-robot'));
		drawWaypoints(color('--ok'));
		if (drag && drag.waypointIndex === undefined) {
			drawPose(drag, color(tool === 'goal' ? '--ok' : '--warn'), tool === 'initial' ? .58 : 1);
		}
	}

	function local(event) {
		const rect = canvas.getBoundingClientRect();
		return [event.clientX - rect.left, event.clientY - rect.top];
	}

	function onPointerDown(event) {
		const point = local(event);
		canvas.setPointerCapture(event.pointerId);
		if (tool === 'pan' && onWaypointMove && isToolsEnabled && event.button === 0 && !drag && !pointers.size) {
			let index = -1, best = WAYPOINT_HIT_PX;
			waypoints.forEach(({x, y}, i) => {
				const [sx, sy] = toScreen(x, y);
				const distance = Math.hypot(point[0] - sx, point[1] - sy);
				if (distance < best) { index = i; best = distance; }
			});
			if (index >= 0) {
				const { x, y, yaw = 0 } = waypoints[index];
				const [sx, sy] = point;
				drag = { pointerId: event.pointerId, waypointIndex: index, x, y, yaw,
					originX: x, originY: y, sx, sy, last: point };
				queue();
				return;
			}
		}
		// 위치 도구는 손가락 하나 · 왼쪽 버튼으로만 놓는다 (오른쪽 · 가운데 버튼은 이동)
		if (tool !== 'pan' && isToolsEnabled && event.button === 0 && !drag && !pointers.size) {
			const [x, y] = toWorld(point[0], point[1]);
			const [sx, sy] = point;
			const defaultYaw = robot?.yaw ?? 0;
			drag = { pointerId: event.pointerId, x, y, yaw: defaultYaw, defaultYaw, sx, sy, last: point };
			queue();
			return;
		}
		if (drag) {
			// 두 번째 손가락은 핀치다: 놓던 자세는 보내지 않고 버린 뒤 두 손가락 확대로 넘긴다 (도구는 그대로)
			pointers.set(drag.pointerId, drag.last);
			drag = null;
			queue();
		}
		pointers.set(event.pointerId, point);
	}

	function onPointerMove(event) {
		const point = local(event);
		if (drag?.pointerId === event.pointerId) {
			// 누른 점이 위치, 끈 방향이 yaw (RViz 와 같다)
			drag.last = point;
			const dx = point[0] - drag.sx;
			const dy = point[1] - drag.sy;
			if (drag.waypointIndex !== undefined) {
				drag.x = drag.originX + dx / view.scale;
				drag.y = drag.originY - dy / view.scale;
			} else {
				drag.yaw = Math.hypot(dx, dy) < DRAG_MIN_PX ? drag.defaultYaw : Math.atan2(-dy, dx);
			}
			queue();
			return;
		}
		const last = pointers.get(event.pointerId);
		if (!last) return;
		if (Math.hypot(point[0] - last[0], point[1] - last[1]) > 0) {
			autoFit = false;
			if (following) setFollowing(false);
		}
		if (pointers.size === 1) {
			view.cx -= (point[0] - last[0]) / view.scale;
			view.cy += (point[1] - last[1]) / view.scale;
		} else {
			// 핀치: 다른 손가락을 고정점으로 두 손가락 거리 비율만큼 확대
			const other = [...pointers].find(([id]) => id !== event.pointerId)[1];
			const before = Math.hypot(last[0] - other[0], last[1] - other[1]);
			const after = Math.hypot(point[0] - other[0], point[1] - other[1]);
			if (before > 0) zoomAt(other[0], other[1], after / before);
		}
		pointers.set(event.pointerId, point);
		queue();
	}

	function onPointerEnd(event) {
		pointers.delete(event.pointerId);
		if (drag?.pointerId !== event.pointerId) return;
		const pose = { x: drag.x, y: drag.y, yaw: drag.yaw };
		const waypointIndex = drag.waypointIndex;
		const wasDragged = Math.hypot(drag.last[0] - drag.sx, drag.last[1] - drag.sy) >= 3;
		const usedTool = tool;
		drag = null;
		setTool('pan');   // 한 번 쓰면 이동으로 돌아간다 (실수로 목표를 또 보내지 않게)
		queue();
		if (event.type !== 'pointerup' || !isToolsEnabled) return;
		if (waypointIndex !== undefined) {
			if (wasDragged) onWaypointMove(waypointIndex, pose);
		} else if (precisionPlacement) {
			updateDraft({...pose, tool: usedTool});
		} else {
			onPose(usedTool, pose);
		}
	}

	function onWheel(event) {
		event.preventDefault();
		const delta = event.deltaMode === 1 ? event.deltaY * 16 : event.deltaY;
		const [sx, sy] = local(event);
		zoomAt(sx, sy, Math.exp(-delta * 0.0015));
		queue();
	}

	canvas.addEventListener('pointerdown', onPointerDown);
	canvas.addEventListener('pointermove', onPointerMove);
	for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) {
		canvas.addEventListener(type, onPointerEnd);
	}
	canvas.addEventListener('wheel', onWheel, { passive: false });
	root.querySelector('.seg')?.addEventListener('click', (event) => {
		const button = event.target.closest('[data-tool]');
		if (!button || button.disabled) return;
		updateDraft(null);
		const next = button.dataset.tool;
		if (precisionPlacement && next !== 'pan' && map && view.scale < PLACEMENT_SCALE) {
			setFollowing(false);
			fitMap(true);
		}
		setTool(next);
	});
	if (zoomControls) {
		k.zoomIn.addEventListener('click', () => { zoomAt(width / 2, height / 2, 1.25); queue(); });
		k.zoomOut.addEventListener('click', () => { zoomAt(width / 2, height / 2, .8); queue(); });
	}
	if (precisionPlacement) {
		k.cancelPlacement.addEventListener('click', () => updateDraft(null));
		k.applyPlacement.addEventListener('click', () => {
			if (!draft || !isToolsEnabled) return;
			const {tool: usedTool, ...pose} = draft;
			updateDraft(null);
			onPose(usedTool, pose);
		});
		k.placement.addEventListener('click', event => {
			const action = event.target.closest('[data-adjust]')?.dataset.adjust;
			if (!action || !draft) return;
			const nudge = .01, turn = Math.PI / 36;
			const [x,y,yaw] = {
				left:[-nudge,0,0], right:[nudge,0,0], up:[0,nudge,0], down:[0,-nudge,0],
				ccw:[0,0,turn], cw:[0,0,-turn],
			}[action];
			const angle = draft.yaw + yaw;
			updateDraft({...draft,x:draft.x+x,y:draft.y+y,yaw:Math.atan2(Math.sin(angle),Math.cos(angle))});
		});
	}
	k.fit.addEventListener('click', fitRobot);
	k.overview.addEventListener('click', () => { setFollowing(false); autoFit = autoFitObserved; isFitted = false; fitMap(); queue(); });
	k.follow.addEventListener('click', () => setFollowing(!following));
	document.addEventListener('themechange', queue);

	return {
		/** WS map 메시지 {seq, info, png(base64)}. null 이면 지도를 지우고 빈 화면 글자를 보인다. */
		setMap(message) {
			if (!message) {
				if (draft) updateDraft(null);
				loadToken += 1;   // 읽는 중인 지도도 버린다
				mapMessage = null;
				if (!map) return;
				map = null;
				isFitted = false;
				autoFit = autoFitObserved;   // 다음 지도가 오면 다시 화면에 맞춘다
				k.empty.hidden = false;
				queue();
				return;
			}
			// seq 가 아니라 메시지로 구별한다: 게이트웨이가 다시 켜지면 seq 는 1 부터 다시 센다
			if (message === mapMessage) return;
			if (!isMapInfo(message.info) || typeof message.png !== 'string' && typeof message.url !== 'string') return;
			mapMessage = message;
			const token = ++loadToken;
			const image = new Image();
			image.onload = () => {
				if (token !== loadToken) return;   // 더 새 지도가 먼저 왔다
				const color = themeColors(root);
				const colors = ['--map-free','--map-occupied','--map-uncertain'].map(color);
				map = { info: message.info, tinted: tint(image, colors) };
				k.empty.hidden = true;
				if (!isFitted || (autoFit && !following)) fitMap();
				queue();
			};
			image.onerror = () => {
				if (token === loadToken && !map) k.empty.textContent = '지도 이미지를 불러오지 못했습니다';
			};
			image.src = message.url ?? `data:image/png;base64,${message.png}`;
		},
		/** 로봇 자세 (map 프레임). 모르면 null. */
		setRobot(pose, odom = null) {
			robot = isPose(pose) ? pose : null;
			const text = robot
				? `현재 위치 · X ${robot.x.toFixed(2)} m · Y ${robot.y.toFixed(2)} m · 방향 ${Math.round((robot.yaw * 180 / Math.PI + 360) % 360) % 360}°`
				: '현재 위치 · 이 지도 기준 좌표 수신 대기';
			if (k.position.textContent !== text) k.position.textContent = text;
			if (following) renderFollowState();
			if (robot && showTrail) {
				const now = performance.now(), previous = trail.slice(-2);
				const distance = previous.length ? Math.hypot(robot.x - previous[0], robot.y - previous[1]) : Infinity;
				const gap = lastTrailAt && now - lastTrailAt > 3000;
				const mapDelta = trailSample && Math.hypot(robot.x - trailSample.pose.x, robot.y - trailSample.pose.y);
				const correction = trailSample?.odom && isPose(odom) && (
					(mapDelta > .18 && mapDelta - Math.hypot(odom.x - trailSample.odom.x, odom.y - trailSample.odom.y) > .16) ||
					(angleDistance(robot.yaw, trailSample.pose.yaw) - angleDistance(odom.yaw, trailSample.odom.yaw) > Math.PI / 10)
				);
				const split = gap || correction || distance > 3 && previous.length;
				if (correction) k.trackingState.hidden = false;
				if (split) trail.push(null, null);
				if (split || distance >= .035) {
					trail.push(robot.x, robot.y);
					if (trail.length > 3200) trail = trail.slice(-3200);
				}
				lastTrailAt = now;
				trailSample = {pose: robot, odom: isPose(odom) ? odom : null};
			}
			if (robot && following) { view.cx = robot.x; view.cy = robot.y; }
			queue();
		},
		clearTrail() {
			trail = [];
			lastTrailAt = 0;
			trailSample = null;
			k.trackingState.hidden = true;
			queue();
		},
		/** WS scan 메시지. 점은 status 의 자세가 아니라 메시지에 실린 그때 자세(pose.map)로 찍는다. */
		setScan(message) {
			const pose = message?.pose?.map;
			const isUsable = Array.isArray(message?.points) && isPose(pose);
			scan = isUsable ? { points: message.points, pose } : null;
			queue();
		},
		setPlan(message) {
			const points = message?.points;
			plan = Array.isArray(points) && points.length >= 4 ? points : null;
			queue();
		},
		setPreview(points) {
			preview = Array.isArray(points) && points.length >= 4 && points.every(isNum) ? points : null;
			queue();
		},
		setWaypoints(points) {
			waypoints = Array.isArray(points) && points.every(isPoint) ? points : [];
			queue();
		},
		/** 목표 {x, y, yaw} (map). yaw 가 없으면 방향 없는 점 (자동 주행 목표). */
		setGoal(pose, margin = null) {
			goal = isPoint(pose) ? pose : null;
			goalMargin = goal && isNum(margin) && margin >= 0 ? margin : null;
			queue();
		},
		setEmptyText(text) {
			k.empty.textContent = text;
		},
		setToolsEnabled(isEnabled) {
			isToolsEnabled = isEnabled;
			if (!isEnabled && draft) updateDraft(null);
			for (const button of root.querySelectorAll('button[data-tool]')) {
				button.disabled = !isEnabled && button.dataset.tool !== 'pan';
			}
			if (!isEnabled && (tool !== 'pan' || drag)) {
				drag = null;
				setTool('pan');
				queue();
			}
		},
		destroy() {
			stop();
			document.removeEventListener('themechange', queue);
		},
	};
}
