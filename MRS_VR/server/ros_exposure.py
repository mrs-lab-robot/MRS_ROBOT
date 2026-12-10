"""Read or adjust the head camera's existing ROS exposure controller."""

import argparse
import json
import sys

import rclpy
from rclpy.signals import SignalHandlerOptions
from rcl_interfaces.msg import Parameter, ParameterValue, ParameterType
from rcl_interfaces.srv import GetParameters, SetParametersAtomically


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--target-luma', type=float)
    parser.add_argument('--serve', action='store_true')
    args = parser.parse_args()
    # This worker waits on stdin; let SIGTERM stop it rather than only stopping ROS.
    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node('mrs_vr_exposure_request')
    get = node.create_client(GetParameters, '/head_stereo_exposure/get_parameters')
    set_parameters = node.create_client(SetParametersAtomically,
        '/head_stereo_exposure/set_parameters_atomically')

    names = ['target_luma', 'enabled', 'min_exposure', 'max_exposure', 'control_gain',
             'exposure_mode', 'fixed_exposure', 'current_exposure', 'update_interval',
             'exposure_step', 'hardware_min_exposure', 'hardware_max_exposure']

    def read_state():
        if not get.wait_for_service(timeout_sec=3):
            raise RuntimeError('请先在 GUI 启动头部双目相机')
        future = get.call_async(GetParameters.Request(names=names))
        rclpy.spin_until_future_complete(node, future, timeout_sec=2)
        if not future.done():
            raise RuntimeError('曝光控制响应超时')
        v = future.result().values
        if len(v) != len(names) or any(value.type == ParameterType.PARAMETER_NOT_SET for value in v):
            raise RuntimeError('曝光参数未就绪，请重启相机 (openarmx_head_vision_h264)')
        return {'target_luma': v[0].double_value, 'enabled': v[1].bool_value,
                'min_exposure_ms': v[2].integer_value / 10,
                'max_exposure_ms': v[3].integer_value / 10,
                'control_gain': v[4].bool_value, 'mode': v[5].string_value,
                'fixed_exposure_ms': v[6].integer_value / 10,
                'current_exposure_ms': v[7].integer_value / 10,
                'update_interval': v[8].double_value,
                'exposure_step_ms': v[9].integer_value / 10,
                'hardware_min_exposure_ms': v[10].integer_value / 10,
                'hardware_max_exposure_ms': v[11].integer_value / 10}

    def request(settings):
        state = read_state()
        settings = {key:value for key,value in settings.items() if value is not None}
        if not settings:
            return state
        proposed = {**state, **settings}
        low, high = state['hardware_min_exposure_ms'], state['hardware_max_exposure_ms']
        if (not low <= proposed['min_exposure_ms'] < proposed['max_exposure_ms'] <= high
                or not low <= proposed['fixed_exposure_ms'] <= high):
            raise ValueError(f'曝光范围须在 {low:.1f}～{high:.1f} ms 内，且下限必须低于上限')
        if settings.get('mode') == 'fixed' and 'fixed_exposure_ms' not in settings:
            settings['fixed_exposure_ms'] = state['current_exposure_ms']
        if not set_parameters.wait_for_service(timeout_sec=3):
            raise RuntimeError('曝光控制暂不可用')
        parameters = []
        for key, value in settings.items():
            if key == 'mode':
                name, parameter = 'exposure_mode', ParameterValue(
                    type=ParameterType.PARAMETER_STRING, string_value=value)
            elif key.endswith('_ms'):
                name = key.removesuffix('_ms')
                parameter = ParameterValue(type=ParameterType.PARAMETER_INTEGER,
                                           integer_value=round(value * 10))
            else:
                name, parameter = key, ParameterValue(
                    type=ParameterType.PARAMETER_DOUBLE, double_value=float(value))
            parameters.append(Parameter(name=name,value=parameter))
        future = set_parameters.call_async(SetParametersAtomically.Request(parameters=parameters))
        rclpy.spin_until_future_complete(node, future, timeout_sec=2)
        if not future.done():
            raise RuntimeError('曝光设置响应超时')
        if not future.result().result.successful:
            raise ValueError(future.result().result.reason)
        return read_state()

    try:
        commands = sys.stdin if args.serve else [json.dumps({'target_luma':args.target_luma})]
        for line in commands:
            try:
                result = request(json.loads(line))
            except ValueError as error:
                result = {'error': str(error), 'invalid': True}
            except Exception as error:
                result = {'error': str(error)}
            print(json.dumps(result), flush=True)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
