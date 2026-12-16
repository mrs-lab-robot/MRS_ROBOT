"""Head lens diagnostics for raw fisheye input and robot preprojection."""

import json
import sys
from head_display import load_head_display_config

import rclpy
from rclpy.signals import SignalHandlerOptions
from rcl_interfaces.msg import Parameter, ParameterValue, ParameterType
from rcl_interfaces.srv import GetParameters, SetParametersAtomically


def main():
    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node('mrs_vr_fisheye_request')
    get = node.create_client(GetParameters, '/vr_video_head/get_parameters')
    set_parameters = node.create_client(SetParametersAtomically,
                                       '/vr_video_head/set_parameters_atomically')
    names = ['stream_layout', 'fisheye_projection', 'fisheye_fov_deg',
             'fisheye_swap_eyes', 'fisheye_flip_y', 'fisheye_left', 'fisheye_right',
             'calibration_id']
    eye_fields = ['centerX', 'centerY', 'radius', 'verticalScale']
    raw_input = False

    def call(client, request):
        if not client.wait_for_service(timeout_sec=3):
            raise RuntimeError('请先启动头部双目图传')
        future = client.call_async(request)
        rclpy.spin_until_future_complete(node, future, timeout_sec=2)
        if not future.done():
            raise RuntimeError('头部图传参数响应超时')
        return future.result()

    def read_state():
        nonlocal raw_input
        values = call(get, GetParameters.Request(names=names)).values
        if len(values) != len(names) or any(v.type == ParameterType.PARAMETER_NOT_SET for v in values[:7]):
            raise RuntimeError('请重启更新后的头部图传程序')
        raw_input = values[0].string_value == 'side_by_side'
        if raw_input:
            return load_head_display_config()['lens']
        if values[0].string_value != 'equirectangular_sbs':
            raise RuntimeError('头部图传不是双目布局')
        if len(values[5].double_array_value) != 4 or len(values[6].double_array_value) != 4:
            raise RuntimeError('机器人镜头参数格式异常')
        return {'projection': values[1].string_value, 'fovDeg': values[2].double_value,
                'swapEyes': values[3].bool_value, 'flipY': values[4].bool_value,
                'left': dict(zip(eye_fields, values[5].double_array_value)),
                'right': dict(zip(eye_fields, values[6].double_array_value)),
                'calibrationId': values[7].string_value}

    def request(settings):
        state = read_state()
        if not settings:
            return state
        proposed = {**state, **settings}
        for side in ('left', 'right'):
            proposed[side] = {**state[side], **settings.get(side, {})}
        if proposed == state:
            return state
        if raw_input:
            raise ValueError('原始鱼眼模式请修改 config/head-display.json 的 lens 并刷新网页')
        parameters = []
        for key, name, kind, field in (
            ('projection', names[1], ParameterType.PARAMETER_STRING, 'string_value'),
            ('fovDeg', names[2], ParameterType.PARAMETER_DOUBLE, 'double_value'),
            ('swapEyes', names[3], ParameterType.PARAMETER_BOOL, 'bool_value'),
            ('flipY', names[4], ParameterType.PARAMETER_BOOL, 'bool_value'),
            ('left', names[5], ParameterType.PARAMETER_DOUBLE_ARRAY, 'double_array_value'),
            ('right', names[6], ParameterType.PARAMETER_DOUBLE_ARRAY, 'double_array_value'),
        ):
            value = proposed[key]
            if kind == ParameterType.PARAMETER_DOUBLE:
                value = float(value)
            elif kind == ParameterType.PARAMETER_DOUBLE_ARRAY:
                value = [float(value[field_name]) for field_name in eye_fields]
            parameters.append(Parameter(name=name, value=ParameterValue(type=kind, **{field: value})))
        result = call(set_parameters, SetParametersAtomically.Request(parameters=parameters)).result
        if not result.successful:
            raise ValueError(result.reason)
        return read_state()

    try:
        apply_config = '--apply-config' in sys.argv
        lines = [json.dumps(load_head_display_config()['lens'])] if apply_config else sys.stdin
        for line in lines:
            try:
                result = request(json.loads(line))
            except ValueError as error:
                result = {'error': str(error), 'invalid': True}
            except Exception as error:
                result = {'error': str(error)}
            print(json.dumps(result), flush=True)
            if apply_config and 'error' in result:
                raise SystemExit(1)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
