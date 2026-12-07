"""
Connection to the robot (Efekan's ROS 2 avatar).

The board decides the command; the robot only plays it.

Board -> robot   topic /go_hri/feedback     (std_msgs/String, JSON)
    {"id": 17, "command": "STRONG", "category": "STRONG", "condition": "reactive",
     "phase": "main", "trial": "problem_03.sgf", "move": "E4", "stamp": 1765300000.123}
    command: STRONG | INTERMEDIATE | WEAK | NEUTRAL

Robot -> board   topic /go_hri/robot_event  (std_msgs/String, JSON)
    {"id": 17, "command": "STRONG", "event": "started", "stamp": 1765300000.140}
    event: started | finished | interrupted | rejected

Backends:
    Ros2Robot   publishes and subscribes with rclpy (ROS 2 must be sourced)
    PrintRobot  prints the JSON on the terminal (development without ROS)
"""

import json
import queue
import sys
import threading

import config


def info(message):
    """Information for the experimenter (stderr)."""
    print(f"[INFO] {message}", file=sys.stderr, flush=True)


class PrintRobot:
    name = "print"

    def __init__(self):
        self.events = queue.Queue()        # (event dict, receive time); always empty here

    def send_feedback(self, payload):
        print(json.dumps(payload, ensure_ascii=False), file=sys.stdout, flush=True)

    def close(self):
        pass


class Ros2Robot:
    name = "ros2"

    def __init__(self):
        try:
            import rclpy
            from rclpy.executors import SingleThreadedExecutor
            from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
            from std_msgs.msg import String
        except ImportError as e:
            raise RuntimeError(
                f"ROS 2 (rclpy) is not available: {e}. Source your ROS 2 installation "
                f"(e.g. 'source /opt/ros/jazzy/setup.bash') or use --robot print.")
        import time

        self._rclpy = rclpy
        self._String = String
        self._time = time
        self.events = queue.Queue()

        rclpy.init()
        self._node = rclpy.create_node("go_hri_board")
        qos = QoSProfile(reliability=ReliabilityPolicy.RELIABLE,
                         history=HistoryPolicy.KEEP_LAST, depth=10)
        self._publisher = self._node.create_publisher(String, config.ROS_FEEDBACK_TOPIC, qos)
        self._node.create_subscription(String, config.ROS_EVENT_TOPIC, self._on_event, qos)

        self._executor = SingleThreadedExecutor()
        self._executor.add_node(self._node)
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()
        info(f"ROS 2 node 'go_hri_board' publishing on {config.ROS_FEEDBACK_TOPIC}, "
             f"listening on {config.ROS_EVENT_TOPIC}")

    def _spin(self):
        try:
            self._executor.spin()
        except Exception:      # executor stopped during shutdown
            pass

    def _on_event(self, msg):
        received = self._time.time()
        try:
            data = json.loads(msg.data)
        except json.JSONDecodeError:
            data = {"event": "invalid_json", "raw": msg.data}
        self.events.put((data, received))

    def send_feedback(self, payload):
        msg = self._String()
        msg.data = json.dumps(payload, ensure_ascii=False)
        self._publisher.publish(msg)

    def close(self):
        try:
            self._executor.shutdown()
            self._node.destroy_node()
            self._rclpy.shutdown()
        except Exception:
            pass


def create_robot(backend):
    if backend == "ros2":
        return Ros2Robot()
    if backend == "print":
        return PrintRobot()
    raise ValueError(f"Unknown robot backend: {backend}")
