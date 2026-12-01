import os
import sys
import subprocess
from pathlib import Path

def find_comfyui(start_dirs):
    """
    Search for ComfyUI folder containing main.py in given directories.
    Returns the path if found, else None.
    """
    for base_dir in start_dirs:
        base_path = Path(base_dir).expanduser()
        if not base_path.exists():
            continue
        for root, dirs, files in os.walk(base_path):
            if "main.py" in files and "ComfyUI" in root:
                return Path(root)
    return None

def run_comfyui(comfy_path):
    """
    Runs ComfyUI using the system's Python interpreter.
    """
    try:
        subprocess.run([sys.executable, "main.py"], cwd=comfy_path, check=True)
    except subprocess.CalledProcessError as e:
        print(f"Error running ComfyUI: {e}")
    except FileNotFoundError:
        print("Python executable not found.")

if __name__ == "__main__":
    # Common search locations for ComfyUI
    search_dirs = [
        "~/ComfyUI",
        "~/Documents",
        "~/Downloads",
        "~/Desktop",
        "C:/",
        "D:/"
    ]

    print("Searching for ComfyUI...")
    comfyui_path = find_comfyui(search_dirs)

    if comfyui_path:
        print(f"Found ComfyUI at: {comfyui_path}")
        run_comfyui(comfyui_path)
    else:
        print("ComfyUI not found in common locations. Please install or specify the path.")
