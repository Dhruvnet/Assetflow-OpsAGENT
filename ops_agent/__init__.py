from pathlib import Path

from dotenv import load_dotenv  # ships with pydantic-settings

load_dotenv(Path(__file__).resolve().parent.parent / ".env")