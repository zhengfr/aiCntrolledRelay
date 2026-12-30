from setuptools import setup, find_packages

setup(
    name="relay_control",
    version="1.0.0",
    description="1路串口继电器 Python 调用库 (COM68 默认)",
    packages=find_packages(),
    install_requires=["pyserial>=3.5"],
    python_requires=">=3.8",
    entry_points={
        "console_scripts": [
            "relay_control=relay_control.cli:main",
        ],
    },
)
