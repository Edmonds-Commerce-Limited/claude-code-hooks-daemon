import os, sys
root = sys.argv[1]
os.makedirs(root, exist_ok=True)
n = 0
for a in range(60):
    for b in range(60):
        for c in range(10):
            os.makedirs(f"{root}/a{a}/b{b}/c{c}", exist_ok=True); n += 1
for a in range(0, 60, 6):
    os.symlink("/etc/hostname", f"{root}/a{a}/lnk")
print(n)
