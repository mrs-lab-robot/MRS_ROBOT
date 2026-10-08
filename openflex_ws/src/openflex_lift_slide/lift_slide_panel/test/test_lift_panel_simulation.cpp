#include <chrono>
#include <cstdlib>
#include <memory>
#include <string>
#include <thread>
#include <vector>

#include <QApplication>
#include <QCoreApplication>
#include <QDockWidget>
#include <QMetaObject>
#include <QMainWindow>
#include <QPushButton>
#include <gtest/gtest.h>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <std_msgs/msg/float64_multi_array.hpp>

#include "lift_slide_panel/lift_panel.hpp"

namespace
{
using namespace std::chrono_literals;

QApplication * application = nullptr;

QApplication & ensureApplication()
{
  if (application == nullptr) {
    static int argc = 1;
    static char app_name[] = "lift_panel_simulation_test";
    static char * argv[] = {app_name, nullptr};
    application = new QApplication(argc, argv);
  }
  return *application;
}

}  // namespace

TEST(LiftPanelSimulation, JointStatesEnableAndPublishManualLiftStep)
{
  qputenv("ROS_DOMAIN_ID", "231");
  qputenv("ROS_HOME", "/tmp");
  qputenv("OPENFLEX_LIFT_SIMULATION_MODE", "true");
  qputenv("OPENFLEX_LIFT_JOINT_STATES_TOPIC", "/joint_states");
  auto & app = ensureApplication();
  (void)app;

  QMainWindow main_window;
  QDockWidget dock_widget(QStringLiteral("Lift Panel"), &main_window);
  auto panel = std::make_unique<lift_slide_panel::LiftPanel>(&dock_widget);
  dock_widget.setWidget(panel.get());
  main_window.addDockWidget(Qt::LeftDockWidgetArea, &dock_widget);
  main_window.show();
  QCoreApplication::processEvents();
  panel->onInitialize();

  QPushButton * up_button = nullptr;
  for (auto * button : panel->findChildren<QPushButton *>()) {
    if (button->text().contains(QStringLiteral("上移"))) {
      up_button = button;
      break;
    }
  }
  ASSERT_NE(up_button, nullptr);

  for (int attempt = 0; attempt < 8; ++attempt) {
    QCoreApplication::processEvents();
    std::this_thread::sleep_for(25ms);
  }
  EXPECT_FALSE(dock_widget.isFloating())
    << "The lift panel must remain docked so it stays visible and clickable in RViz.";
  ASSERT_FALSE(up_button->isEnabled())
    << "Without fresh lift feedback, motion controls must remain disabled.";

  auto test_node = std::make_shared<rclcpp::Node>("lift_panel_simulation_test_peer");
  auto joint_publisher = test_node->create_publisher<sensor_msgs::msg::JointState>(
    "/joint_states", rclcpp::SensorDataQoS());
  std::vector<double> received_step;
  auto step_subscription = test_node->create_subscription<std_msgs::msg::Float64MultiArray>(
    "/lift_manual_position_controller/step_command",
    rclcpp::SystemDefaultsQoS(),
    [&received_step](const std_msgs::msg::Float64MultiArray::SharedPtr message) {
      received_step = message->data;
    });
  (void)step_subscription;

  sensor_msgs::msg::JointState joint_state;
  joint_state.name = {"lift_joint"};
  joint_state.position = {0.0};
  joint_state.velocity = {0.0};
  for (int attempt = 0; attempt < 80 && !up_button->isEnabled(); ++attempt) {
    joint_publisher->publish(joint_state);
    QCoreApplication::processEvents();
    std::this_thread::sleep_for(25ms);
  }

  ASSERT_TRUE(up_button->isEnabled())
    << "In simulation mode, /joint_states feedback should enable lift movement.";

  up_button->click();
  for (int attempt = 0; attempt < 80 && received_step.empty(); ++attempt) {
    rclcpp::spin_some(test_node);
    QCoreApplication::processEvents();
    std::this_thread::sleep_for(25ms);
  }

  ASSERT_EQ(received_step.size(), 2U);
  EXPECT_GT(received_step[0], 0.0);
  EXPECT_GT(received_step[1], 0.0);

  test_node.reset();
  rclcpp::shutdown();
  EXPECT_TRUE(QMetaObject::invokeMethod(
      panel.get(), "onUiTimer", Qt::DirectConnection))
    << "The lift panel timer should remain callable during RViz shutdown.";
  panel->close();
  panel.reset();
}
