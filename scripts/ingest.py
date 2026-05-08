#!/usr/bin/env python3
"""CLI para indexar documentos (PDF, CSV) en Qdrant.

Uso:
    python scripts/ingest.py ruta/al/manual.pdf \
        --manual "Fusion Cloud EPM Operations Guide" \
        --module "Integration" \
        --doc-type oracle_support

    python scripts/ingest.py ruta/al/errores.csv \
        --manual "Oracle Error Codes" \
        --module "Database"
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.chunking.factory import SUPPORTED_EXTENSIONS  # noqa: E402
from app.services.indexer import index_document        # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Indexa un documento en Qdrant usando el pipeline de chunking.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("file_path", help=f"Ruta al archivo ({', '.join(sorted(SUPPORTED_EXTENSIONS))})")
    parser.add_argument("--manual", required=True, help="Nombre del manual o fuente (va en los metadatos)")
    parser.add_argument("--module", default="General", help="Módulo del sistema (ej. Integration, GL, EPM)")
    parser.add_argument(
        "--doc-type",
        default="oracle_support",
        choices=["oracle_support", "manual", "faq"],
        help="Tipo de documento PDF — controla chunk_size/overlap (ignorado para CSV)",
    )

    args = parser.parse_args()
    file_path = Path(args.file_path).resolve()

    if not file_path.exists():
        print(f"Error: no se encontró el archivo '{file_path}'", file=sys.stderr)
        sys.exit(1)

    if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        print(
            f"Error: formato '{file_path.suffix}' no soportado. "
            f"Aceptados: {', '.join(sorted(SUPPORTED_EXTENSIONS))}",
            file=sys.stderr,
        )
        sys.exit(1)

    doc_metadata = {"source_manual": args.manual, "module": args.module}

    print(f"Indexando '{file_path.name}'  [tipo: {args.doc_type}]")
    print(f"  Manual : {args.manual}")
    print(f"  Módulo : {args.module}")

    total = index_document(str(file_path), doc_metadata, args.doc_type)

    print(f"\nListo. {total} chunks indexados en Qdrant.")


if __name__ == "__main__":
    main()
