import pytest

from rebel import rversion
from rebel.models import Ecosystem, PackageSpec, Requirement
from rebel.sources.cran import parse_requirements
from rebel.sources.dcf import parse_dcf


def test_dcf_continuation_lines():
    text = "Package: a\nImports: x,\n        y\n\nPackage: b\nVersion: 1\n"
    recs = list(parse_dcf(text))
    assert recs == [{"Package": "a", "Imports": "x, y"}, {"Package": "b", "Version": "1"}]


def test_dcf_rejects_garbage():
    with pytest.raises(ValueError):
        list(parse_dcf("no colon here"))


def test_parse_requirements():
    assert parse_requirements("R (>= 3.5.0), methods,\n Rcpp (>= 1.0-1)") == [
        Requirement("R", ">=", "3.5.0"),
        Requirement("methods"),
        Requirement("Rcpp", ">=", "1.0-1"),
    ]
    assert parse_requirements("") == []


def test_index_fields(cran_packages):
    sf = next(p for p in cran_packages if p.name == "sf")
    assert sf.version == "1.0-19"
    assert "GDAL (>= 2.0.1)" in sf.system_requirements
    assert Requirement("Rcpp") in sf.linking_to
    assert sf.tarball_url.endswith("/src/contrib/sf_1.0-19.tar.gz")


@pytest.mark.parametrize(
    "a,b,expected",
    [("1.0-19", "1.0.19", 0), ("1.0-2", "1.0-10", -1), ("0.99", "0.99.1", -1), ("2", "1.9.9", 1)],
)
def test_rversion_compare(a, b, expected):
    assert rversion.compare(a, b) == expected


def test_rversion_satisfies():
    assert rversion.satisfies("4.4.2", ">=", "4.4.0")
    assert not rversion.satisfies("4.3.3", ">=", "4.4.0")
    assert rversion.satisfies("1.0", "", "")


def test_package_spec_parse():
    assert PackageSpec.parse("Seurat") == PackageSpec("Seurat")
    assert PackageSpec.parse("r:Seurat") == PackageSpec("Seurat")
    assert PackageSpec.parse("bioc:DESeq2") == PackageSpec("DESeq2", Ecosystem.BIOC)
    with pytest.raises(ValueError):
        PackageSpec.parse("py:numpy")


def test_recommended_builds_are_all_kept(cran_packages):
    matrix = [p for p in cran_packages if p.name == "Matrix"]
    assert [(p.version, p.path) for p in matrix] == [("1.7-6", "4.7.0/Recommended"), ("1.7-6", "")]
    assert matrix[0].tarball_url.endswith("/src/contrib/4.7.0/Recommended/Matrix_1.7-6.tar.gz")


def test_contents_parsing_multiarch_headers():
    from rebel.contents import _parse_contents, missing_items

    lines = [
        "usr/include/x86_64-linux-gnu/curl/curl.h       web/libcurl4-openssl-dev,web/libcurl4-gnutls-dev\n",
        "usr/include/png.h                             libdevel/libpng-dev\n",
        "usr/lib/x86_64-linux-gnu/pkgconfig/libcurl.pc web/libcurl4-openssl-dev\n",
    ]
    got = {(k, key): pkgs for k, key, pkgs in _parse_contents(lines)}
    assert got[("h", "curl/curl.h")] == ["libcurl4-openssl-dev", "libcurl4-gnutls-dev"]
    assert got[("h", "png.h")] == ["libpng-dev"]
    assert got[("pc", "libcurl")] == ["libcurl4-openssl-dev"]
    assert missing_items("fatal error: curl/curl.h: No such file or directory") == [("h", "curl/curl.h")]


def test_missing_items_autoconf_and_deb_suggestion():
    from rebel.contents import FileIndex, missing_items

    log = (
        "checking for udunits2.h... no\n"
        "configure: error: gdal-config not found or not executable.\n"
        "  Configuration failed because libudunits2.so was not found. Try installing:\n"
        "    * deb: libudunits2-dev (Debian, Ubuntu, ...)\n"
        "    * rpm: udunits2-devel (Fedora, EPEL, ...)\n"
    )
    items = missing_items(log)
    assert ("h", "udunits2.h") in items
    assert ("bin", "gdal-config") in items
    assert ("deb", "libudunits2-dev") in items
    index = FileIndex({"h": {"udunits2.h": ["libudunits2-dev"]}, "pc": {}, "bin": {}})
    assert index.lookup("deb", "libudunits2-dev") == ["libudunits2-dev"]
    assert index.lookup("deb", "udunits2-devel") == []  # not a package of this distribution


def test_r_limit_from_build_log():
    from rebel.scan import r_limit
    log = "Engine.cpp:855:21: error: 'Rf_allocLang' was not declared in this scope; did you mean"
    assert r_limit(log, "4.3.3") == (">=", "4.4.0", "uses Rf_allocLang, missing from R 4.3.3")
    assert r_limit("ERROR: a 'NAMESPACE' file is required", "4.3.3")[:2] == ("<", "3.0.0")
    assert r_limit("ERROR: compilation failed", "4.3.3") is None


def test_missing_program_cmake():
    from rebel.contents import missing_items
    assert ("bin", "cmake") in missing_items("error: RcppParallel requires cmake (>= 3.5); cmake was not found")
    assert ("bin", "cmake") in missing_items("checking for cmake... no\n")
    assert ("bin", "zlib") not in missing_items("checking for zlib.h... no")


def test_more_missing_patterns():
    from rebel.contents import missing_items
    assert ("pc", "fftw3") in missing_items("Package 'fftw3', required by 'virtual:world', not found")
    assert ("bin", "cmake") in missing_items("foo\ncmake not found\nbar")


def test_special_and_lib_patterns():
    from rebel.contents import missing_items
    assert ("apt", "default-jdk") in missing_items("configure: error: Java interpreter '/usr/bin/java' does not work")
    assert ("apt", "xvfb") in missing_items("error: [tcl] no display name and no $DISPLAY environment variable.")
    assert ("lib", "gmp") in missing_items("checking for __gmpz_init in -lgmp... no")
    assert ("deb", "protobuf-compiler") in missing_items("Please install the 'protobuf-compiler' package for your system.")
