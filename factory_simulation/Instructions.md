# Multi Welding Arm Simulation

## Arc-v2 web dashboard on Fedora

From the Orchestra repository root, use the Python environment for arc-v2.
The dashboard serves Three.js and the arm geometry locally. The web view
only requires a WebGL 2 browser. Start the order once in the browser.

```bash
python3 -m src.phd_simulation.arc.dashboard --participant P01 --order 500 --port 8768
```

Open [the dashboard](http://127.0.0.1:8768) and follow the
[operator guide](../src/phd_simulation/arc/README.md#panel-local).
The remainder of this document applies to optional ROS simulation.

## Follow the dashboard in Gazebo and RViz

Use a separate simulation-only ROS domain, with no hardware controllers.
After installing the dependencies below, rebuild this version of the package
in the Humble workspace. Source the workspace and set the same ROS domain
in all simulation terminals. Run the standard launch command below with
`use_sim_time:=true`. Check that `ros2 topic echo /clock --once` receives
simulation time. If the Gazebo clock has no ROS bridge, start one in its own terminal.

```bash
ros2 run ros_gz_bridge parameter_bridge '/clock@rosgraph_msgs/msg/Clock[ignition.msgs.Clock'
```

Run **only one** welding cell manager. For dashboard control use this
command in place of the standalone welding sequence below.

```bash
ros2 run mas_orchestra_digital_twin welding_cell_manager.py --ros-args \
  -p use_sim_time:=true -p dashboard_url:=http://127.0.0.1:8768
```

The manager requires loopback HTTP and simulation time. If using a local
Linux container, the manager needs access to the same loopback network
as the dashboard. The follower samples `/twin/state` every 0.2 s of ROS time.
It sends updated targets on `/arm_controller/joint_trajectory` for
`A01`–`A06` mapped to `r1`–`r6` in controller order, ignores standalone commands
and holds its last target on a connection failure. Arc-v2 continues when
Gazebo is paused. On resume the manager reads the latest snapshot.
Check `ros2 control list_controllers` and `ros2 topic echo /joint_states --once`.
The browser renders target poses, without feedback from ROS joint encoders.
The process variables and tube path are illustrative simulation data.

Without `dashboard_url` the standalone conveyor retains its own clock.
Supported commands include `inspection_r1`, `preventive_r1`, `major_r1`,
`urgent_r1`, `pause_r1` and `continue_r1`. The suffix selects r1 through r6.
Standalone service waits for activation. Dashboard service follows arc-v2 durations.

## Pre-requisites and Ignition installation

It is assumed that any distro of ROS 2 is already installed.
To avoid possible errors, please update your system and install the following ROS 2 dependencies.

```bash
sudo apt-get update
sudo apt-get install ros-$ROS_DISTRO-joint-state-publisher ros-$ROS_DISTRO-xacro ros-$ROS_DISTRO-joint-state-publisher-gui ros-$ROS_DISTRO-tf2-* ros-$ROS_DISTRO-rviz-default-plugins
```

To install Ignition to work with ROS 2, run the following command:

```bash
sudo apt-get install ros-$ROS_DISTRO-ros-gz
```

The ros-gz package from source can be found here 
https://github.com/gazebosim/ros_gz/tree/humble

> [!IMPORTANT]
> Additionally, to be able to communicate our simulation with ROS 2, it is needed to use a package called 'ros_gz_bridge' and 'gz_ros2_control'. This packages provides a network bridge which enables the exchange of messages between ROS 2 and Gazebo transport, and provide each robot arm's trajectories. You can install this packages by typing:

```bash
sudo apt-get install ros-$ROS_DISTRO-ros-ign-bridge
```

```bash
sudo apt install ros-$ROS_DISTRO-gz-ros2-control
```
## Steps for launching the simulation
1) Clone the "mas_orchestra_digital_twin" package into your "src" directory (Inside a workspace)
2) Run the following comand in one terminal: 
```bash
colcon build --packages-select mas_orchestra_digital_twin
source install/setup.bash
ros2 launch mas_orchestra_digital_twin simulation_launcher.launch.py 
```
## In a second terminal, activate welding sequence:
```bash
ros2 run mas_orchestra_digital_twin welding_cell_manager.py
```

## In third terminal, activate or send robots to maintenance:
```bash
ros2 topic pub --once /welding_cell/command std_msgs/msg/String "{data: maintenance_r1}"
```
```bash
ros2 topic pub --once /welding_cell/command std_msgs/msg/String "{data: activate_r1}"
```

### Debug section:

If the welding secuence executable is not found, give all permitions to the file from /mas_orchestra_digital_twin/:
```bash
chmod +x src/mas_orchestra_digital_twin/scripts/welding_cell_manager.py
```




https://github.com/user-attachments/assets/528ee45a-0e9b-41e0-8419-a46de16cf53f

