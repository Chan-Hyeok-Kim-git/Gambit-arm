# Troubleshooting & Engineering Decision Log

체스 로봇 팔(Doosan M0609 + ROS 2 Humble + MoveIt 2 → 추후 Isaac Sim) 프로젝트 개발 과정에서 발생한 **실패 사례, 로그 증거, 가설 검증, 아키텍처 전환 근거**를 기록합니다.

---

## 0. 테스트 환경 기준 (2026-12-07)

| 항목 | 사양 / 버전 |
| --- | --- |
| Host OS | Windows 11 |
| CPU / RAM | Intel Core i7-10510U @ 1.80GHz (4C/8T) / 16.0GB RAM |
| GPU | NVIDIA GeForce MX250 (2GB VRAM) + Intel UHD Graphics |
| Storage | 704GB SSD (약 647GB 여유) |
| Linux / ROS 2 | WSL2 (`Ubuntu-22.04`) + ROS 2 Humble Desktop + `ros-humble-moveit` (`2.5.10`) |
| Robot Package | `DoosanRobotics/doosan-robot2` (`humble@70ade21`), Model: `m0609` |
| Container | Docker Desktop (WSL2 Integration) + `doosanrobot/dsr_emulator:3.0.1` |

> **환경 제약 및 설계 원칙**
> - `MX250 (2GB)`는 RTX 코어 및 VRAM 부족으로 로컬 Isaac Sim 실행 불가.
> - 노트북(WSL2)에서는 **ROS 2 + MoveIt 2 + RViz2**로 체스 모션 플래닝·상태 머신·제어 파이프라인을 완성하고, 추후 RTX GPU 환경에서 시뮬레이터 백엔드만 Isaac Sim으로 교체하는 분리 전략을 채택함.

---

## Issue #1. WSL2 초기 설치 후 배포판 미등록 및 `.wslconfig` 권한 오류

- **일시**: 2026-12-07
- **증상**
  1. `Out-File -FilePath "$env:USERPROFILE\.wslconfig"` 및 메모장 열기 시 `UnauthorizedAccessException` / *"이 파일을 열 수 있는 권한이 없습니다"* 발생.
  2. 관리자 PowerShell에서 `wsl --install -d Ubuntu-22.04` 실행 후 재부팅했으나, `wsl -d Ubuntu-22.04` 실행 시 아래 오류 발생:
     ```text
     제공된 이름의 배포가 없습니다.
     오류 코드: Wsl/Service/WSL_E_DISTRO_NOT_FOUND
     ```
     `wsl -l -v` 확인 결과 설치된 배포 목록이 비어 있음.
- **원인**
  1. 기존 `.wslconfig` 파일이 관리자/SYSTEM 소유권(또는 WSL Settings 앱 관리)으로 생성되어 일반 사용자 쓰기 불가.
  2. WSL 자체가 미설치 상태였던 PC에서는 첫 `wsl --install`이 Windows WSL 기능 활성화까지만 수행하고 재부팅하며, 배포판 다운로드는 재부팅 이후 재실행이 필요함.
- **해결**
  - 재부팅 완료 상태에서 `wsl --install -d Ubuntu-22.04`를 1회 재실행하여 Ubuntu 22.04 정상 설치.
  - 16GB RAM 환경에서 WSL2 기본 메모리 상한(8GB)으로 충분하므로 `.wslconfig`는 블로커로 두지 않고 진행(필요 시 WSL Settings GUI로 조정 가능).

---

## Issue #2. Docker Desktop ↔ WSL2 연동 시 `docker.sock` 권한 거부

- **일시**: 2026-12-07
- **증상**
  - Docker Desktop `Settings → WSL integration → Ubuntu-22.04` 활성화 후 Ubuntu 터미널에서 `docker ps` 실행 시 오류:
    ```text
    permission denied while trying to connect to the docker API at unix:///var/run/docker.sock
    ```
- **원인**
  - WSL2 내 Linux 사용자(`chan`)가 `docker` 그룹에 소속되지 않아 `/var/run/docker.sock` 접근 권한이 없음.
- **해결 및 검증**
  ```bash
  sudo groupadd -f docker
  sudo usermod -aG docker $USER
  newgrp docker
  docker ps
  ```
  - `CONTAINER ID   IMAGE ...` 정상 출력 확인.

---

## Issue #3. `dsr_bringup2_rviz.launch.py (mode:=virtual)` — `dsr_emulator:3.0.1` 제어권 타임아웃 및 `STATE_SAFE_OFF(3)` 고착

- **일시**: 2026-12-07
- **실행 명령**
  ```bash
  ros2 launch dsr_bringup2 dsr_bringup2_rviz.launch.py mode:=virtual host:=127.0.0.1 port:=12345 model:=m0609
  ```

### 시도 1: 기본 빌드 (`DRCF_VERSION:2`)로 최초 실행
- **증상**: RViz2 `RobotModel`에 빨간 에러 표시, 로봇 링크 전체가 `(0,0,0)` 원점에 겹쳐서 표시됨. `spawner_dsr_controller2`·`spawner_joint_state_broadcaster`가 `/dsr01/controller_manager/list_controllers`를 무한 대기.
- **로그 증거**:
  ```text
  [dsr_hw_interface2]: Connected to DRCF
  [dsr_hw_interface2]: INITIAL MANAGE_ACCESS_CONTROL_FORCE_REQUEST called
  [dsr_hw_interface2]: ROBOT_STATE : STATE_SAFE_OFF
  Timeout
  ...
  [ERROR] [dsr_hw_interface2]: INITIAL STATE CALL FAILURE !!
  [ERROR] [ros2_control_node-6]: process has died [exit code -6]
  ```

### 시도 2: 재실행 (`DRCF_VERSION:2`) — 컨트롤러 활성화 성공했으나 모션 명령 전부 거절
- **증상**:
  - 1회 한정으로 부팅 핸드셰이크 통과 (`INITIAL AUTHORITY GRANTED !!!` → `INITIAL STATE_STANDBY !!!` → `INITIAL CONTROL_SERVO_ON called` → `DRCF version = GF03020000`, `m_nVersionDRCF = 3020000` → `Configured and activated dsr_controller2` & `joint_state_broadcaster`), RViz2에 M0609 정상 기립.
  - 그러나 직후 로그 하단에 아래 에러 출력:
    ```text
    [ros2_control_node-6] Timeout
    [ros2_control_node-6] [ERROR] [dsr_controller2]: Disconnected.. Please check out Ethernet Cable..
    ```
  - 서비스 호출 검증 결과:
    - `/dsr01/system/get_robot_state` → `robot_state=3` (`STATE_SAFE_OFF`), `success=True`
    - `/dsr01/system/set_robot_mode {robot_mode: 1}` → `success=False`
    - `/dsr01/system/set_robot_control {robot_control: 3}` (`CONTROL_RESET_SAFET_OFF`) → `success=False`
    - `/dsr01/motion/move_joint` → `success=False` (RViz2 무반응)

### 시도 3: 가설 검증 — `DRCF_VER=3` 재빌드 (에뮬레이터 `GF03020000` 버전 일치 테스트)
- **가설**: 에뮬레이터 이미지(`dsr_emulator:3.0.1`) 내부 버전이 `GF03020000 (v3.02)`인데, `dsr_hardware2`/`dsr_controller2`가 `DRCF_VERSION:2`로 컴파일되어 핸드셰이크가 꼬였을 가능성.
- **실험**:
  ```bash
  colcon build --symlink-install --packages-select dsr_hardware2 dsr_controller2 dsr_realtime_control --cmake-args -DDRCF_VER=3
  ```
- **결과 (기각)**:
  ```text
  [dsr_hw_interface2]: INITIAL AUTHORITY GRANTED !!!
  [dsr_hw_interface2]: INITIAL CONTROL_SERVO_ON called
  [dsr_hw_interface2]: AUTHORITY : MONITORING_ACCESS_CONTROL_LOSS
  [dsr_hw_interface2]: ROBOT_STATE : STATE_SAFE_OFF
  [ERROR] [dsr_hw_interface2]: INITIAL STATE CALL FAILURE !!
  ```
  `DRCF_VER=3` 빌드에서는 서보 온 직후 제어권을 즉시 상실(`MONITORING_ACCESS_CONTROL_LOSS`)하며 부팅 자체가 실패. (`DRCF_VER=2`로 원복.)

### 시도 4: 가설 검증 — Docker 에뮬레이터 부팅 지연(Race Condition) 분석 및 `TimerAction(12.0)` 분리
- **에뮬레이터 내부 로그(`docker logs dsr01_emulator`) 증거**:
  ```text
  [2026-12-07 06:42:01.223][info ][DRAS] [AuthorityManager] - System Version: GF03020000
  [1796625714.063]#TARGET MODE: Real IO Control Mode
  [DRFL][CNDKSocket][run][fail to poll]: 0
  [1796625714.063]#INFO: 3003, OPERATION_CLIENT_DISCONNECTED, Param1=API, Param2=1
  [1796625714.064]TRANSFER COTROL(ACCEPT): GIVE(DRAS) TAKE(UnKnown)
  [2026-12-07 06:42:06.036][info ][DRAS] [Monitoring] Robot state changed to 3
  [2026-12-07 06:42:06.221][debug][DRAS] [AuthorityManager] Real authority state has been changed from 2 to 3
  [2026-12-07 06:42:06.223][debug][DRAS] [AuthorityManager] There is no client which has a virtual authority.
  ```
- **가설**: `dsr_bringup2_rviz.launch.py`가 `run_emulator_node`와 `control_node`를 `0s`에 동시 실행하는 반면, WSL2 Docker 에뮬레이터의 DRAS 초기화에 ~11~12초가 소요되어 10초 타임아웃이 발생할 가능성.
- **실험**: `dsr_bringup2_rviz.launch.py`에서 `control_node`와 스포너들을 `TimerAction(period=12.0)`으로 지연 실행.
- **결과 (기각)**:
  - 12초 후 `Connection refused` 없이 **첫 시도에 `Connected to DRCF` 성공**.
  - 그러나 직후 `INITIAL MANAGE_ACCESS_CONTROL_FORCE_REQUEST called` → `Timeout` → `INITIAL STATE CALL FAILURE !!`가 동일하게 재발.

### 최종 원인 판정 및 아키텍처 전환 결정
- **판정**: 단순 부팅 타이밍이나 `DRCF_VER` 플래그 문제가 아니라, 비공개 컨테이너 `doosanrobot/dsr_emulator:3.0.1`이 **WSL2 + Docker Desktop 환경에서 DRFL 제어권 핸드셰이크를 안정적으로 유지하지 못하는 환경 호환성 한계**로 판정.
- **전환 결정**:
  1. 노트북 가상 개발 환경에서는 두산 Docker 에뮬레이터(`dsr_emulator`) 의존성을 제거하고, **`dsr_moveit_config_m0609` + `ros2_control` 가상 하드웨어(MockSystem)** 로 전환.
  2. 어차피 최종 목표인 **Isaac Sim 연동**에서는 두산 에뮬레이터(`MoveJoint`) 대신 표준 ROS 2 인터페이스(`/joint_states`, MoveIt 2, `FollowJointTrajectory`)를 사용하므로, 이 전환이 최종 아키텍처와도 일관성이 높음.

---

## Issue #4. `dsr_moveit_config_m0609/demo.launch.py` 단독 실행 시 `PackageNotFoundError` 및 토픽 불일치

- **일시**: 2026-12-07
- **증상**:
  ```bash
  ros2 launch dsr_moveit_config_m0609 demo.launch.py
  ```
  실행 시 아래 에러 발생:
  ```text
  PackageNotFoundError: "package 'm0609_moveit_config' not found"
  ```
- **원인 분석**:
  1. 두산 공식 MoveIt 진입점은 `dsr_bringup2_moveit.launch.py` (`start.launch.py` + Docker 에뮬레이터)이며, 단독 실행용 `demo.launch.py`에는 `MoveItConfigsBuilder("m0609")`에 `package_name` 인자가 누락되어 기본 규칙(`m0609_moveit_config`)으로 패키지를 탐색함.
  2. `robot_state_publisher`에 두산 브링업 네임스페이스용 `remappings=[("/joint_states", "/dsr01/joint_states")]`가 남아 있어, 루트 네임스페이스(`/joint_states`)로 발행하는 단독 `ros2_control_node`와 토픽이 불일치함.
- **해결**:
  - `dsr_moveit2/dsr_moveit_config_m0609/launch/demo.launch.py`에서 위 2곳 수정:
    1. `MoveItConfigsBuilder("m0609")` → `MoveItConfigsBuilder("m0609", package_name="dsr_moveit_config_m0609")`
    2. `robot_state_publisher`의 `remappings`를 `[]`로 변경
  - `colcon build --symlink-install --packages-select dsr_moveit_config_m0609` 재빌드.
- **검증 결과**:
  - Docker 없이 2초 내 RViz2 + MoveIt 2(`manipulator` 그룹, Interactive Marker, 31 fps) 정상 실행.
  - 끝단 마커 드래그 후 `Plan & Execute` 실행 시 **`Executed`** 및 실제 로봇 링크 추종 성공 확인.

---

## 기록 템플릿 (이후 이슈 추가용)

```markdown
## Issue #N. <짧은 제목>

- **일시**: YYYY-MM-DD
- **증상**: (명령어 + 에러 메시지/스크린샷 경로)
- **가설**:
- **시도 & 로그 증거**:
- **원인**:
- **해결 / 결정**:
- **검증 결과**:
```
