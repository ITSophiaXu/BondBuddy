"""Hold a kernel lock until the Node caller closes stdin, including after a crash."""

import os
import sys
import time


def hold(path):
    with open(path, "a+b") as lock:
        if os.name == "nt":
            import msvcrt
            if not os.fstat(lock.fileno()).st_size:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except PermissionError:
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        print("locked", flush=True)
        sys.stdin.buffer.read(1)


if __name__ == "__main__":
    hold(sys.argv[1])
