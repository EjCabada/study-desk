"""Course and assignment hub."""

from study_desk.integrations.tools import load_study_ui, packaged_bin_dir

ui = load_study_ui(packaged_bin_dir())
