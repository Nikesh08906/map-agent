"""Rendering a delivered result into files: HTML (for PDF), PDF, DOCX, CSV and JSON.

Inputs are the stored ``ReportDocument`` JSON, our own chart SVGs and recorded computations.
Every piece of text is escaped for its target format. PDF and DOCX are produced in an
isolated subprocess (``runner.py``) with no network, no environment and memory/time limits.
"""
