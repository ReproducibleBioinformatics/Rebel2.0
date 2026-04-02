import argparse
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import scanpy as sc
from scipy import io

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Sample File used for E2E tests of REBEL with scanpy."
    )
    parser.add_argument(
        "--data-dir",
        required=True,
        type=Path,
        help="Directory where all the data is located",
    )

    parser.add_argument(
        "--results-dir",
        required=True,
        type=Path,
        help="Directory where all the results are going to be dumped.",
    )
    args = parser.parse_args()

    data_dir: Path = args.data_dir
    results_dir: Path = args.results_dir

    results_dir.mkdir(exist_ok=True)

    mtx_file = data_dir / "matrix.mtx.gz"
    features_file = data_dir / "features.tsv.gz"
    barcodes_file = data_dir / "barcodes.tsv.gz"

    for f in [mtx_file, features_file, barcodes_file]:
        if not f.is_file():
            print(f"Error: file {f} not found.")
            sys.exit(1)

    sc.settings.verbosity = 2
    sc.settings.set_figure_params(dpi=120, facecolor="white")

    # load sparse matrix (transpose so cells=rows)
    X = io.mmread(mtx_file).T.tocsr()

    genes = pd.read_csv(features_file, header=None, sep="\t")
    barcodes = pd.read_csv(barcodes_file, header=None)

    adata = sc.AnnData(X)
    adata.var_names = genes[0].astype(str).values
    adata.obs_names = barcodes[0].astype(str).values

    print(f"✅ Loaded AnnData: {adata.n_obs} cells × {adata.n_vars} genes")

    # ---------- SUBSAMPLE ----------
    np.random.seed(42)
    if adata.n_obs > 500:
        sel = np.random.choice(adata.n_obs, size=500, replace=False)
        adata = adata[sel, :].copy()

    # ---------- PREPROCESSING ----------
    sc.pp.normalize_total(adata, target_sum=1e4)
    sc.pp.log1p(adata)

    # HVGs
    sc.pp.highly_variable_genes(adata, n_top_genes=1000)
    adata = adata[:, adata.var.highly_variable].copy()

    # scaling + PCA + neighbors + clustering + UMAP
    sc.pp.scale(adata, max_value=10)
    sc.tl.pca(adata, svd_solver="arpack")
    sc.pp.neighbors(adata, n_neighbors=10, n_pcs=40)
    sc.tl.louvain(adata, resolution=0.5)
    sc.tl.umap(adata, random_state=42)

    # ---------- SAVE RESULTS ----------
    df = adata.obs.copy()
    df[["UMAP_1", "UMAP_2"]] = adata.obsm["X_umap"]
    out_csv = results_dir / "scanpy_clusters_umap.csv"
    df.to_csv(out_csv, index=True)  # index = cell id
    print("✅ Results saved to", out_csv)

    # salva anche l’oggetto AnnData
    adata_file = results_dir / "adata_script3.h5ad"
    adata.write(adata_file)
    print("✅ AnnData saved to", adata_file)

    fig = sc.pl.umap(
        adata,
        color=["louvain"],
        return_fig=True,
        show=False,
    )
    fig.axes[0].set_title("Scanpy UMAP — Louvain clustering")

    out_png = results_dir / "umap_louvain.png"
    fig.savefig(out_png, dpi=300, bbox_inches="tight")
    plt.show(fig)

    print("✅ Plot saved to", out_png)
