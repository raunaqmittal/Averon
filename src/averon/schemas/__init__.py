"""
Pydantic v2 data contracts — zero external framework dependencies.

All schemas in this package are plain Pydantic v2 models.
They are imported by api/, orchestration/, and service modules.
They do NOT import from fastapi, langgraph, or psycopg.
"""
