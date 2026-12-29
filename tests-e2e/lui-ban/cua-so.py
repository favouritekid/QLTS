#!/usr/bin/env python3
"""Một cửa sổ lệnh thật cho diễn tập: bash tương tác chạy trong pty, như người trực vừa nối ssh vào máy.

    cua-so.py <thư mục>

Đọc lệnh điều khiển từ fifo ``<thư mục>/lenh``, mỗi dòng một lệnh:
    go <chữ>   gõ chữ ấy rồi Enter
    ctrl-c     bấm Ctrl-C
    dong       rớt mạng: đóng đầu pty phía sshd rồi thoát, không báo trước cho bash
Mọi thứ hiện trên cửa sổ ghi nối vào ``<thư mục>/man-hinh``. Dấu nhắc là ``<<mã thoát>>``.
"""
import fcntl
import os
import pty
import select
import signal
import struct
import sys
import termios


def main() -> None:
    thu_muc = sys.argv[1]
    pid, chu = pty.fork()
    if pid == 0:
        # Script diễn tập mở cửa sổ này bằng lệnh nền (`&`) nên nó thừa hưởng "bỏ qua Ctrl-C", và mọi lệnh gõ trong cửa sổ cũng vậy.
        # Phiên ssh thật thì không.
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.signal(signal.SIGQUIT, signal.SIG_DFL)
        os.environ["PS1"] = "<<$?>> "
        os.execvp("bash", ["bash", "--noprofile", "--norc", "-i"])
    fcntl.ioctl(chu, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 220, 0, 0))
    # Mở cả hai chiều để không gặp EOF mỗi khi một lượt ghi đóng fifo.
    lenh = os.open(os.path.join(thu_muc, "lenh"), os.O_RDWR)
    dem = b""
    with open(os.path.join(thu_muc, "man-hinh"), "ab", buffering=0) as man_hinh:
        while True:
            san_sang, _, _ = select.select([chu, lenh], [], [])
            if chu in san_sang:
                try:
                    ra = os.read(chu, 65536)
                except OSError:
                    ra = b""
                if not ra:
                    return
                man_hinh.write(ra)
            if lenh not in san_sang:
                continue
            dem += os.read(lenh, 65536)
            while b"\n" in dem:
                dong, dem = dem.split(b"\n", 1)
                if dong.startswith(b"go "):
                    os.write(chu, dong[3:] + b"\r")
                elif dong == b"ctrl-c":
                    os.write(chu, b"\x03")
                elif dong == b"dong":
                    os.close(chu)
                    return
                else:
                    raise SystemExit("lệnh điều khiển lạ: %r" % dong)


if __name__ == "__main__":
    main()
