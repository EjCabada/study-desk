"""Resolve the shared UI facade for chat views and controller actions."""

from study_desk.integrations.tools import load_study_ui, packaged_bin_dir

ui = load_study_ui(packaged_bin_dir())
