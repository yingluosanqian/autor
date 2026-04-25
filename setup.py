"""autor — auto-research over a typed graph (work + paper nodes)."""
from setuptools import find_packages, setup

setup(
    name="autor",
    version="0.1.0",
    description="LLM-driven research-graph exploration: work nodes (code+report) + paper nodes (abstract+key_idea).",
    packages=find_packages(),
    include_package_data=True,
    package_data={"autor": ["prompts/*.md"]},
    python_requires=">=3.9",
    install_requires=[
        "tqdm>=4.0",
        "agent_session>=0.1.0",
    ],
    entry_points={
        "console_scripts": [
            "autor = autor.cli:main",
        ],
    },
)
