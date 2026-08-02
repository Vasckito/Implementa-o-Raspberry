# -*- coding: utf-8 -*-
"""Coloca a raiz do projecto no sys.path para os testes importarem os modulos."""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
