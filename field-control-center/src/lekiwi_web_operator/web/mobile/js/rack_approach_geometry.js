// Rack standoff is measured from the LiDAR origin, independently of the
// collision envelope. Callers must provide the verified base-to-LiDAR offset.
export const RACK_LIDAR_REFERENCE = 'lidar_origin';
export const RACK_LIDAR_DISTANCE_CM = 35;

function requirePose(pose, label) {
  if (!pose || !['x', 'y', 'yaw'].every(key => Number.isFinite(pose[key])))
    throw new TypeError(`${label} requires finite x, y and yaw`);
}

function requireOffset(offset) {
  if (!offset || !['x', 'y'].every(key => Number.isFinite(offset[key])))
    throw new TypeError('A verified base-to-LiDAR x/y offset is required');
}

export function lidarOriginInMap(pose, lidarOffset) {
  requirePose(pose, 'Robot pose');
  requireOffset(lidarOffset);
  const c = Math.cos(pose.yaw), s = Math.sin(pose.yaw);
  return {
    x: pose.x + c * lidarOffset.x - s * lidarOffset.y,
    y: pose.y + s * lidarOffset.x + c * lidarOffset.y,
  };
}

export function rackTargetFromLidar(face, lidarOffset) {
  requirePose(face, 'Rack face');
  requireOffset(lidarOffset);
  const c = Math.cos(face.yaw), s = Math.sin(face.yaw);
  const distance = RACK_LIDAR_DISTANCE_CM / 100;
  return {
    x: face.x - distance * c - (c * lidarOffset.x - s * lidarOffset.y),
    y: face.y - distance * s - (s * lidarOffset.x + c * lidarOffset.y),
    yaw: face.yaw,
  };
}

export function lidarRackDistanceCm(face, pose, lidarOffset) {
  requirePose(face, 'Rack face');
  const origin = lidarOriginInMap(pose, lidarOffset);
  return 100 * ((face.x - origin.x) * Math.cos(face.yaw)
    + (face.y - origin.y) * Math.sin(face.yaw));
}
