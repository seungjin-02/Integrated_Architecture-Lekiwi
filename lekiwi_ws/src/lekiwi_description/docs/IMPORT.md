# ROS 모델 구성

`urdf/lekiwi.urdf.xacro`가 몸체, 세 바퀴, SO101 팔과 카메라 프레임을 조립합니다. 메시 경로는 `package://lekiwi_description/meshes/`를 사용합니다. ROS 패키지는 Isaac Sim 설치 없이 사용할 수 있습니다.

`config/camera_mounts.json`에는 카메라 프레임의 기준 자세가 있습니다. 실제 거리 측정이나 팔 정렬에는 장비별로 보정한 값을 사용하세요. [모델 출처](SOURCE.md) · [프레임](FRAME_MIGRATION.md)
