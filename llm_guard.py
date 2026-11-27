"""Own a model server and stop it when the requesting Python process exits."""
import argparse
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import time
from background_runtime import NO_WINDOW


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--owner',type=int,required=True)
    parser.add_argument('--stop-file',type=Path,required=True)
    parser.add_argument('command',nargs=argparse.REMAINDER)
    args=parser.parse_args()
    command=args.command[1:] if args.command[:1]==['--'] else args.command
    if not command:raise RuntimeError('Missing server command')
    handle=None
    if os.name=='nt':
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
        kernel.WaitForSingleObject.restype=wintypes.DWORD
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=kernel.OpenProcess(0x00100000,False,args.owner)
        if not handle:return 2
        def owner_alive():return kernel.WaitForSingleObject(handle,0)==258
    else:
        def owner_alive():
            try:os.kill(args.owner,0);return True
            except OSError:return False
    child=None
    try:
        if not owner_alive():return 2
        child=subprocess.Popen(command,creationflags=NO_WINDOW,
                               stdout=sys.stdout or subprocess.DEVNULL,stderr=sys.stderr or subprocess.DEVNULL)
        while child.poll() is None:
            if args.stop_file.exists() or not owner_alive():break
            time.sleep(.25)
        return child.poll() or 0
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            try:child.wait(timeout=10)
            except subprocess.TimeoutExpired:child.kill();child.wait()
        if handle:kernel.CloseHandle(handle)
        args.stop_file.unlink(missing_ok=True)


if __name__=='__main__':sys.exit(main())
