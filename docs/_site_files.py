"""Keep site links relative to the same sources readers see in the checkout."""

from pathlib import Path

from mkdocs.structure.files import File, Files

REFERENCED_FILES = (
    "README.md",
    "camera_simulator_mcp/geometry_contract.py",
    "schemas/v1/request.schema.json",
    "schemas/v1/response.schema.json",
    "tests/fixtures/telecentric_affine.json",
    "tests/test_mcp_acceptance.py",
)


def on_files(files, config):
    root = Path(config.docs_dir).parent
    site_files = Files(file for file in files if file.src_dir != config.docs_dir)
    docs_paths = (
        f"docs/{file.src_uri}"
        for file in files
        if file.src_dir == config.docs_dir and file.inclusion.is_included()
    )
    for path in (*docs_paths, *REFERENCED_FILES):
        site_files.append(File(path, str(root), config.site_dir, config.use_directory_urls))
    return site_files
