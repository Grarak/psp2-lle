#!/usr/bin/env python3
"""Summarise a run of tools/boot_capture.py: why it ended, how far it got and its last progress."""
import argparse
import json
from pathlib import Path
from boot_capture import module_milestones


def summarize(path):
    progress_path = path / 'progress.json'
    progress = json.loads(progress_path.read_text()) if progress_path.exists() else []
    uart_path = path / 'uart.log'
    uart = uart_path.read_text(errors='replace') if uart_path.exists() else ''
    milestones = module_milestones(uart)
    result_path = path / 'result.json'
    result = json.loads(result_path.read_text()) if result_path.exists() else None
    last = progress[-1] if progress else {}
    previous = progress[-2] if len(progress) > 1 else None
    progress_lines = []
    if previous:
        for field, label in (
            ('virtual_time_ns', 'virtual time (ns)'),
            ('arm_instruction_count', 'accounted ARM instructions'),
            ('uart_lines', 'UART lines'),
        ):
            before, after = previous.get(field), last.get(field)
            if before is not None and after is not None and before >= 0 and after >= 0:
                progress_lines.append(f'{label}: {after - before:+d} since preceding sample')
        if (previous.get('timer_control') == last.get('timer_control') and
                previous.get('system_timer_ticks') is not None and
                last.get('system_timer_ticks') is not None):
            delta = last['system_timer_ticks'] - previous['system_timer_ticks']
            progress_lines.append(f'firmware timer ticks: {delta:+d} (same control word; reset still possible)')
    status = last.get('qemu_status', {}).get('status', 'not recorded')
    return {
        'capture': str(path),
        'stop_reason': result['stop_reason'] if result else 'no stop reason recorded',
        'observation_error': result.get('error') if result else None,
        'observed_host_seconds': last.get('host_seconds', result.get('host_seconds') if result else None),
        'observed_virtual_elapsed_seconds': last.get('virtual_elapsed_seconds'),
        'last_sample_qemu_status': status,
        'uart_lines': len(uart.splitlines()),
        'last_module_milestone': milestones[-1] if milestones else None,
        'progress': progress_lines,
        'snapshot': result.get('snapshot') if result else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    report = summarize(args.capture)
    if args.json:
        print(json.dumps(report, indent=2))
        return
    print(report['capture'])
    print(f"Observed: {report['observed_host_seconds']} host seconds, "
          f"{report['observed_virtual_elapsed_seconds']} virtual seconds, "
          f"{report['uart_lines']} UART lines")
    print('Stop reason: ' + report['stop_reason'])
    if report['observation_error']:
        print('Observation error: ' + report['observation_error'])
    print('Last sampled QEMU status: ' + report['last_sample_qemu_status'])
    if report['snapshot']:
        print('Snapshot: ' + json.dumps(report['snapshot']))
    milestone = report['last_module_milestone']
    if milestone:
        print('Last module event: ' + milestone['message'])
    for line in report['progress']:
        print(line)


if __name__ == '__main__':
    main()
