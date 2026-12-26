"""The forge runner: trial execution driven by config (ADR-0001, ADR-0003).

``forge run`` executes a trial's stages for every document of its corpus
through a per-stage content-keyed cache, and stamps the trial's content hash
on everything it writes. The harness knows no pipeline: stages, components,
services and settings all come from the trial config and the catalogs.
"""
