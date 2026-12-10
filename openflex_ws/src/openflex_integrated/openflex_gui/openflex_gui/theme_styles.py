#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Theme stylesheet definitions for the OpenFlex GUI.
Extracted from main_window.py to reduce coupling.
"""

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QLabel, QTextEdit

from .workflow_ui import workflow_styles


def get_base_stylesheet() -> str:
    """Return the base light-theme stylesheet."""
    return """
        QMainWindow, QWidget#appRoot {
            background: #eef2f7;
            color: #1b2839;
            font-family: "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
            font-size: 12px;
        }
        QFrame#topBar {
            background: #ffffff;
            border-bottom: 1px solid #d4deea;
        }
        QLabel#brandIcon {
            background: #ffffff;
            border: 1px solid #d4deea;
            border-radius: 6px;
        }
        QLabel#appTitle {
            color: #1b2839;
            font-size: 16px;
            font-weight: 700;
        }
        QLabel#healthStatus {
            color: #16836e;
            font-size: 11px;
            font-weight: 700;
        }
        QLabel#runtimeModeLabel {
            color: #53647a;
            font-weight: 700;
        }
        QLabel#runtimeModeStatus {
            color: #16836e;
            font-size: 10px;
            font-weight: 700;
        }
        QLabel#runtimeModeStatus[mode="sim"] {
            color: #a15c00;
        }
        QPushButton#runtimeModeRealButton,
        QPushButton#runtimeModeSimButton {
            background: #f2f5fa;
            color: #53647a;
            border-color: #d4deea;
            padding: 0 8px;
            min-height: 28px;
        }
        QPushButton#runtimeModeRealButton:checked,
        QPushButton#runtimeModeSimButton:checked {
            background: #1e5bd3;
            color: #ffffff;
            border-color: #1e5bd3;
        }
        QPushButton#simulationBackendIsaacSim[selected="true"],
        QPushButton#simulationBackendArena[selected="true"] {
            background: #1e5bd3;
            color: #ffffff;
            border-color: #1e5bd3;
            font-weight: 700;
        }
        QLabel#platformLabel, QLabel#sideFooter, QLabel#pageSubtitle,
        QLabel#panelCopy, QLabel#cardCopy, QLabel#controlStepCopy {
            color: #708096;
        }
        QLabel#avatar {
            background: #e7edf7;
            color: #34527f;
            border-radius: 14px;
            font-size: 10px;
            font-weight: 700;
        }
        QToolButton#themeToggleButton {
            background: transparent;
            color: #53647a;
            border: 1px solid #d4deea;
            border-radius: 5px;
            font-size: 17px;
            font-weight: 600;
        }
        QToolButton#rosDomainButton, QToolButton#batteryModeButton {
            background: transparent;
            color: #53647a;
            border: 1px solid #d4deea;
            border-radius: 5px;
            padding: 4px 8px;
            font-size: 11px;
        }
        QToolButton#rosDomainButton:hover, QToolButton#batteryModeButton:hover {
            background: #f2f5fa;
        }
        QToolButton#themeToggleButton:hover {
            background: #f2f5fa;
        }
        QToolButton#sidebarToggle {
            background: transparent;
            color: #53647a;
            border: 1px solid #d4deea;
            border-radius: 5px;
            font-size: 18px;
            font-weight: 600;
            padding: 0;
        }
        QToolButton#sidebarToggle:hover {
            background: #f2f5fa;
        }
        QFrame#sideBar {
            background: #ffffff;
            border-right: 1px solid #d4deea;
        }
        QLabel#workspaceLabel {
            color: #8592a4;
            font-size: 10px;
            font-weight: 700;
            padding: 0 8px 6px 8px;
        }
        QLabel#sideFooter {
            font-size: 10px;
            line-height: 1.5;
            padding: 10px 8px;
        }
        QPushButton#navButton, QPushButton#simulationNavButton {
            background: transparent;
            color: #607087;
            border: none;
            border-radius: 5px;
            text-align: left;
            padding-left: 14px;
            font-weight: 500;
        }
        QPushButton#navButton:hover, QPushButton#simulationNavButton:hover {
            background: #f2f5fa;
        }
        QPushButton#navButton:checked, QPushButton#simulationNavButton:checked {
            background: #e8efff;
            color: #1751c6;
            font-weight: 700;
        }
        QPushButton#navButton[sidebarCollapsed="true"],
        QPushButton#simulationNavButton[sidebarCollapsed="true"] {
            text-align: center;
            padding-left: 0px;
            padding-right: 0px;
        }
        QStackedWidget#pageStack, QScrollArea#pageScroll,
        QScrollArea#pageScroll > QWidget > QWidget {
            background: #eef2f7;
            border: none;
        }
        QLabel#pageTitle {
            color: #1b2839;
            font-size: 27px;
            font-weight: 700;
        }
        QFrame#controlWorkflow, QFrame#vrCard, QFrame#voiceCard, QFrame#videoTransferCard, QFrame#sensorCard,
        QFrame#dataCollectionConditions, QFrame#dataCollectionControls,
        QFrame#dataCollectionFrequencyCard, QFrame#dataCollectionSourcesCard,
        QFrame#dataCollectionSaveCard, QFrame#dataConditionCardWholebody,
        QFrame#dataConditionCardSchema,
        QFrame#sensorOverviewCard, QFrame#sensorCameraCard, QFrame#sensorLidarCard,
        QFrame#sensorLocalizationCard, QFrame#sensorTactileCard,
        QFrame#sensorRadarCard, QFrame#dataCollectionFrequencyCard,
        QFrame#dataCollectionSourcesCard, QFrame#dataCollectionSaveCard,
        QFrame#collectionFrequencyCard, QFrame#collectionSourcesCard,
        QFrame#collectionSaveCard, QFrame#collectionStatusCard,
        QFrame#collectionConditionCardWholebody, QFrame#collectionConditionCardSchema,
        QFrame#singleEntrySessionCard, QFrame#singleEntrySessionControls {
            background: #ffffff;
            border: 1px solid #d4deea;
            border-radius: 7px;
        }
        QGroupBox#inferenceModelCard, QGroupBox#inferenceTopologyCard,
        QGroupBox#inferenceInputsCard, QGroupBox#inferenceTaskCard,
        QGroupBox#inferencePreflightCard, QGroupBox#inferenceRuntimeCard,
        QFrame#inferenceInputsCard {
            background: #ffffff;
            border: 1px solid #d4deea;
            border-radius: 7px;
            margin-top: 9px;
            padding: 12px 14px 12px 14px;
            color: #33465f;
            font-weight: 700;
        }
        QGroupBox#inferenceModelCard::title, QGroupBox#inferenceTopologyCard::title,
        QGroupBox#inferenceInputsCard::title, QGroupBox#inferenceTaskCard::title,
        QGroupBox#inferencePreflightCard::title, QGroupBox#inferenceRuntimeCard::title {
            subcontrol-origin: margin;
            left: 12px;
            padding: 0 4px;
        }
        QFrame[standardLogPanel="true"] {
            background: #172235;
            border-color: #263750;
            border: 1px solid #263750;
            border-radius: 7px;
        }
        QLabel[standardLogTitle="true"] {
            color: #f2f6fb;
            font-size: 16px;
            font-weight: 700;
        }
        QWidget#controlPage QLabel[standardLogTitle="true"],
        QWidget#sensorsPage QLabel[standardLogTitle="true"],
        QWidget#dataCollectionPage QLabel[standardLogTitle="true"],
        QWidget#dataManagementPage QLabel[standardLogTitle="true"],
        QWidget#trainingPage QLabel[standardLogTitle="true"],
        QWidget#inferencePage QLabel[standardLogTitle="true"],
        QWidget#simulationControlPanel QLabel[standardLogTitle="true"],
        QWidget#deployPage QLabel[standardLogTitle="true"] {
            color: #f2f6fb;
            font-size: 16px;
            font-weight: 700;
        }
        QTextEdit[standardLogView="true"] {
            background: #172235;
            color: #e4edf8;
            border: none;
            selection-background-color: #31527e;
            padding: 8px;
            font-family: "Monospace";
            font-size: 12pt;
        }
        QPushButton[variant="text"][standardLogClear="true"] {
            color: #c7d4e5;
            background: transparent;
            border: none;
            min-height: 28px;
            font-size: 12px;
        }
        QPushButton[variant="text"][standardLogClear="true"]:hover {
            background: #29374d;
        }
        QLabel#inferenceHint {
            color: #708096;
            font-weight: 400;
        }
        QLabel#inferenceRuntimeStatus {
            color: #a96814;
            font-weight: 700;
        }
        QFrame#sensorRadarCard QFrame#sensorLidarCard,
        QFrame#sensorRadarCard QFrame#sensorLocalizationCard {
            background: transparent;
            border: none;
        }
        QFrame#dataSourceGroupCamera, QFrame#dataSourceGroupTactile,
        QFrame#dataSourceGroupLidar, QFrame#dataSourceGroupRobot,
        QFrame#dataConditionCardWholebody, QFrame#dataConditionCardSchema,
        QFrame#collectionSourceGroupCamera, QFrame#collectionSourceGroupLidar,
        QFrame#collectionSourceGroupTactile, QFrame#collectionSourceGroupRobot,
        QFrame#collectionConditionCardWholebody, QFrame#collectionConditionCardSchema,
        QFrame#collectionConditionCardCamera, QFrame#collectionConditionCardTactile,
        QFrame#collectionConditionCardRobot, QFrame#collectionConditionCardScene,
        QFrame#collectionConditionCardTask, QFrame#collectionConditionCardSensor,
        QFrame#collectionConditionCardEnv {
            background: #f7f9fc;
            border: 1px solid #dbe5f1;
            border-radius: 6px;
        }
        QLabel#deploymentEyebrow {
            color: #708096;
            font-size: 10px;
            letter-spacing: 1px;
        }
        QFrame#deploymentTaskCard, QFrame#deploymentActions {
            background: #ffffff;
            border: 1px solid #d4deea;
            border-radius: 7px;
        }
        QFrame#deploymentTaskCard[selected="true"] {
            background: #f7faff;
            border-color: #9ebbe9;
        }
        QLabel#deploymentCardTitle {
            color: #1b2839;
            font-size: 13px;
            font-weight: 700;
        }
        QLabel#deploymentCardFlag {
            color: #708096;
            font-family: "JetBrains Mono", "Noto Sans Mono", monospace;
            font-size: 10px;
        }
        QLabel#deploymentCardCopy {
            color: #6b7d93;
            font-size: 10px;
        }
        QLabel#deploymentCardStatus {
            color: #16836e;
            font-size: 10px;
            font-weight: 700;
        }
        QFrame#panelHeader {
            background: #ffffff;
            border: none;
            border-bottom: 1px solid #dbe5f1;
        }
        QPushButton#handModeButton {
            min-width: 58px;
            min-height: 28px;
            padding: 0 10px;
            background: #ffffff;
            color: #284568;
            border: 1px solid #b9c8da;
            border-radius: 7px;
            font-size: 11px;
            font-weight: 700;
        }
        QPushButton#handModeButton:hover {
            background: #f1f6ff;
            border-color: #6f96cf;
            color: #1751c6;
        }
        QPushButton#handModeButton:checked {
            background: #eaf1ff;
            border-color: #81a4db;
            color: #1751c6;
        }
        QFrame#controlStep {
            background: #ffffff;
            border: none;
            border-bottom: 1px solid #dbe5f1;
        }
        QFrame#controlStep[primaryStep="true"] {
            background: #f7faff;
        }
        QLabel#panelTitle, QLabel#cardTitle, QLabel#logTitle {
            color: #1b2839;
            font-size: 15px;
            font-weight: 700;
        }
        QLabel#kicker {
            color: #7358a5;
            font-size: 10px;
            font-weight: 700;
        }
        QLabel#stepNumber {
            background: #e8efff;
            color: #1751c6;
            border-radius: 15px;
            font-weight: 700;
        }
        QPushButton {
            min-height: 34px;
            padding: 0 12px;
            background: #ffffff;
            color: #41526a;
            border: 1px solid #d4deea;
            border-radius: 5px;
            font-weight: 600;
        }
        QPushButton:hover {
            background: #f2f5fa;
        }
        QPushButton:disabled, QToolButton:disabled {
            color: #a0acbb;
            background: #eef1f5;
            border-color: #dce3eb;
        }
        QPushButton[variant="primary"] {
            background: #1e5bd3;
            color: #ffffff;
            border-color: #1e5bd3;
        }
        QPushButton[variant="primary"]:hover {
            background: #174fb9;
        }
        QPushButton#videoSourceButton:checked {
            background: #1e5bd3;
            color: #ffffff;
            border-color: #1e5bd3;
        }
        QPushButton#videoSourceButton:checked:hover {
            background: #174fb9;
        }
        QPushButton[variant="danger"], QToolButton[variant="danger"] {
            background: #f6e6e6;
            color: #ad3838;
            border: 1px solid #eed3d3;
            border-radius: 5px;
        }
        QPushButton[variant="text"] {
            background: transparent;
            border: none;
            color: #8fa4bb;
            padding: 0 5px;
        }
        QPushButton[variant="primary"]:disabled,
        QPushButton[variant="danger"]:disabled,
        QPushButton[variant="secondary"]:disabled,
        QToolButton[variant="danger"]:disabled {
            color: #a0acbb;
            background: #eef1f5;
            border-color: #dce3eb;
        }
        QCheckBox {
            color: #53647a;
            spacing: 7px;
        }
        QLabel#deploymentStatus {
            color: #176f60;
            font-weight: 700;
        }
        QSplitter::handle {
            background: transparent;
            width: 12px;
        }
        QScrollBar:vertical {
            width: 10px;
            background: #e7edf4;
            border: none;
        }
        QScrollBar::handle:vertical {
            min-height: 28px;
            background: #aebccd;
            border-radius: 5px;
        }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
            height: 0;
        }
        QWidget#simulationCollectionSegment QLabel#collectionStatus,
        QWidget#simulationCollectionSegment QLabel#collectionProgress,
        QWidget#simulationSensorConfigurationPage QLabel#singleEntrySessionStatus {
            font-size: 13px;
        }
        QWidget#simulationCollectionSegment QLabel[state],
        QWidget#simulationSensorConfigurationPage QLabel[state] {
            font-size: 13px;
        }
        QWidget#simulationSensorConfigurationPage QLabel#collectionReadySummary {
            font-size: 13px;
        }
    """


def get_night_theme_overrides() -> str:
    """Return the night theme stylesheet overrides."""
    return """
        QMainWindow, QWidget#appRoot {
            background: #111827;
            color: #e7edf5;
        }
        QFrame#topBar, QFrame#sideBar,
        QFrame#controlWorkflow, QFrame#vrCard, QFrame#voiceCard, QFrame#videoTransferCard, QFrame#sensorCard,
        QFrame#dataCollectionConditions, QFrame#dataCollectionControls,
        QFrame#dataCollectionFrequencyCard, QFrame#dataCollectionSourcesCard,
        QFrame#dataCollectionSaveCard, QFrame#dataConditionCardWholebody,
        QFrame#dataConditionCardSchema,
        QFrame#collectionFrequencyCard, QFrame#collectionSourcesCard,
        QFrame#collectionSaveCard, QFrame#collectionStatusCard,
        QFrame#collectionConditionCardWholebody, QFrame#collectionConditionCardSchema,
        QFrame#singleEntrySessionCard, QFrame#singleEntrySessionControls,
        QFrame#sensorOverviewCard, QFrame#sensorCameraCard, QFrame#sensorLidarCard,
        QFrame#sensorLocalizationCard, QFrame#sensorTactileCard,
        QFrame#sensorRadarCard,
        QFrame#dataSourceGroupCamera, QFrame#dataSourceGroupTactile,
        QFrame#dataSourceGroupLidar, QFrame#dataSourceGroupRobot,
        QFrame#dataConditionCardWholebody, QFrame#dataConditionCardSchema,
        QFrame#panelHeader,
        QFrame#controlStep, QFrame#controlStep[primaryStep="true"],
        QFrame#deploymentTaskCard, QFrame#deploymentActions {
            background: #182235;
            border-color: #2c3a4f;
        }
        QGroupBox#inferenceModelCard, QGroupBox#inferenceTopologyCard,
        QGroupBox#inferenceInputsCard, QGroupBox#inferenceTaskCard,
        QGroupBox#inferencePreflightCard, QGroupBox#inferenceRuntimeCard,
        QFrame#inferenceInputsCard {
            background: #182235;
            border-color: #2c3a4f;
            color: #d9e3ef;
        }
        QLabel#inferenceHint {
            color: #9eacc0;
        }
        QLabel#inferenceRuntimeStatus {
            color: #f2bd72;
        }
        QFrame#deploymentTaskCard[selected="true"] {
            background: #1e304d;
            border-color: #4b79c5;
        }
        QFrame#topBar {
            border-bottom-color: #2c3a4f;
        }
        QFrame#sideBar {
            border-right-color: #2c3a4f;
        }
        QFrame#panelHeader, QFrame#controlStep {
            border-bottom-color: #2c3a4f;
        }
        QFrame#dataSourceGroupCamera, QFrame#dataSourceGroupTactile,
        QFrame#dataSourceGroupLidar, QFrame#dataSourceGroupRobot,
        QFrame#dataConditionCardWholebody, QFrame#dataConditionCardSchema,
        QFrame#collectionSourceGroupCamera, QFrame#collectionSourceGroupLidar,
        QFrame#collectionSourceGroupTactile, QFrame#collectionSourceGroupRobot,
        QFrame#collectionConditionCardWholebody, QFrame#collectionConditionCardSchema,
        QFrame#collectionConditionCardCamera, QFrame#collectionConditionCardTactile,
        QFrame#collectionConditionCardRobot, QFrame#collectionConditionCardScene,
        QFrame#collectionConditionCardTask, QFrame#collectionConditionCardSensor,
        QFrame#collectionConditionCardEnv {
            background: #202d42;
            border-color: #34445c;
        }
        QPushButton#handModeButton {
            background: #182235;
            color: #c8d7ed;
            border-color: #50627d;
        }
        QPushButton#handModeButton:hover {
            background: #20385f;
            border-color: #7199d4;
            color: #9cc0ff;
        }
        QPushButton#handModeButton:checked {
            background: #20385f;
            border-color: #7199d4;
            color: #9cc0ff;
        }
        QLabel#brandIcon {
            background: #202c40;
            border-color: #38485f;
        }
        QLabel#appTitle, QLabel#pageTitle, QLabel#panelTitle,
        QLabel#cardTitle, QLabel#controlStepTitle, QLabel#statusText {
            color: #edf3fa;
        }
        QLabel#runtimeModeLabel {
            color: #aab7c9;
        }
        QLabel#runtimeModeStatus {
            color: #70dca5;
        }
        QLabel#runtimeModeStatus[mode="sim"] {
            color: #f2bd72;
        }
        QLabel#platformLabel, QLabel#sideFooter, QLabel#pageSubtitle,
        QLabel#panelCopy, QLabel#cardCopy, QLabel#controlStepCopy,
        QCheckBox, QLabel#deploymentEyebrow, QLabel#deploymentCardFlag,
        QLabel#deploymentCardCopy {
            color: #9eacc0;
        }
        QLabel#deploymentCardTitle {
            color: #edf3fa;
        }
        QLabel#deploymentStatus {
            color: #70dca5;
        }
        QLabel#workspaceLabel {
            color: #8290a5;
        }
        QLabel#avatar {
            background: #29364b;
            color: #c9d7ea;
        }
        QPushButton#navButton, QPushButton#simulationNavButton {
            color: #aab7c9;
        }
        QPushButton#navButton:hover, QPushButton#simulationNavButton:hover {
            background: #202c40;
        }
        QPushButton#navButton:checked, QPushButton#simulationNavButton:checked {
            background: #20385f;
            color: #8eb5ff;
        }
        QToolButton#sidebarToggle {
            color: #c9d7ea;
            border-color: #3a4a61;
        }
        QToolButton#sidebarToggle:hover {
            background: #202c40;
        }
        QStackedWidget#pageStack, QScrollArea#pageScroll,
        QScrollArea#pageScroll > QWidget > QWidget {
            background: #111827;
        }
        QLabel#stepNumber {
            background: #233c65;
            color: #a8c6ff;
        }
        QPushButton, QToolButton#themeToggleButton, QToolButton#rosDomainButton,
        QToolButton#batteryModeButton {
            background: #202c40;
            color: #d9e3ef;
            border-color: #3a4a61;
        }
        QPushButton#runtimeModeRealButton,
        QPushButton#runtimeModeSimButton {
            background: #202c40;
            color: #d9e3ef;
            border-color: #3a4a61;
        }
        QPushButton#runtimeModeRealButton:checked,
        QPushButton#runtimeModeSimButton:checked {
            background: #3574e8;
            color: #ffffff;
            border-color: #3574e8;
        }
        QPushButton#simulationBackendIsaacSim[selected="true"],
        QPushButton#simulationBackendArena[selected="true"] {
            background: #3574e8;
            color: #ffffff;
            border-color: #3574e8;
            font-weight: 700;
        }
        QPushButton:hover, QToolButton#themeToggleButton:hover, QToolButton#rosDomainButton:hover,
        QToolButton#batteryModeButton:hover {
            background: #29374d;
        }
        QPushButton:disabled, QToolButton:disabled {
            color: #657287;
            background: #192233;
            border-color: #2b374a;
        }
        QPushButton[variant="primary"] {
            background: #3574e8;
            border-color: #3574e8;
            color: #ffffff;
        }
        QPushButton[variant="primary"]:hover {
            background: #2866d5;
        }
        QPushButton[variant="danger"], QToolButton[variant="danger"] {
            background: #46282f;
            color: #ffb4b4;
            border-color: #69404a;
        }
        QPushButton[variant="text"] {
            background: transparent;
            color: #9eb0c7;
            border: none;
        }
        QScrollBar:vertical {
            background: #182235;
        }
        QScrollBar::handle:vertical {
            background: #53627a;
        }
    """


def apply_theme_to_window(window, is_night_theme: bool):
    """
    Apply the complete theme stylesheet to a window and configure widget palettes.

    Args:
        window: QMainWindow instance to apply theme to
        is_night_theme: True for night theme, False for light theme
    """
    stylesheet = get_base_stylesheet()
    if is_night_theme:
        stylesheet += get_night_theme_overrides()
    stylesheet += workflow_styles(is_night_theme)
    window.setStyleSheet(stylesheet)

    placeholder_palette_role = QPalette.ColorRole.PlaceholderText
    for log_view in window.findChildren(QTextEdit):
        if log_view.property('standardLogView'):
            palette = log_view.palette()
            palette.setColor(QPalette.ColorRole.Base, QColor('#172235'))
            palette.setColor(QPalette.ColorRole.Text, QColor('#e4edf8'))
            palette.setColor(placeholder_palette_role, QColor('#a9b8cc'))
            log_view.setPalette(palette)
    for log_title in window.findChildren(QLabel):
        if log_title.property('standardLogTitle'):
            palette = log_title.palette()
            palette.setColor(QPalette.ColorRole.WindowText, QColor('#f2f6fb'))
            log_title.setPalette(palette)
