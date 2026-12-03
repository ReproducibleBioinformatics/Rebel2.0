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
    from rebel.contents import FileIndex, _parse_contents

    lines = [
        "usr/include/x86_64-linux-gnu/curl/curl.h       web/libcurl4-openssl-dev,web/libcurl4-gnutls-dev\n",
        "usr/include/png.h                             libdevel/libpng-dev\n",
        "usr/lib/x86_64-linux-gnu/pkgconfig/libcurl.pc web/libcurl4-openssl-dev\n",
    ]
    got = {(k, key): pkgs for k, key, pkgs in _parse_contents(lines)}
    assert got[("h", "curl/curl.h")] == ["libcurl4-openssl-dev", "libcurl4-gnutls-dev"]
    assert got[("h", "png.h")] == ["libpng-dev"]
    assert got[("pc", "libcurl")] == ["libcurl4-openssl-dev"]
    index = FileIndex({"pc": {"libcurl": ["libcurl4-openssl-dev"]}, "h": {"curl/curl.h": ["libcurl4-openssl-dev"]},
                       "bin": {"cmake": ["cmake"]}, "lib": {"gmp": ["libgmp-dev"]}})
    assert index.which("curl/curl.h") == ["libcurl4-openssl-dev"]
    assert index.which("libcurl.pc") == ["libcurl4-openssl-dev"]
    assert index.which("/usr/bin/cmake") == ["cmake"]
    assert index.which("libgmp.so") == ["libgmp-dev"]


def test_agent_protocol(tmp_path):
    """The agent is any command: JSON context on stdin, one suggestion on stdout."""
    from rebel.agent import CommandAgent, Suggestion

    script = tmp_path / "agent.py"
    script.write_text(
        "import json, sys\n"
        "ctx = json.load(sys.stdin)\n"
        "if 'udunits2.h' in ctx['log']:\n"
        "    print(json.dumps({'action': 'apt', 'packages': ['libudunits2-dev'], 'reason': 'header'}))\n"
        "else:\n"
        "    print(json.dumps({'action': 'give_up', 'reason': 'unknown'}))\n")
    agent = CommandAgent(f"python3 {script}")
    s = agent.suggest({"log": "fatal error: udunits2.h: No such file or directory"})
    assert (s.action, s.packages) == ("apt", ["libudunits2-dev"])
    assert agent.suggest({"log": "something else"}).action == "give_up"
    assert Suggestion.parse({"action": "apt", "packages": ["bad name; rm -rf /"]}).action == "give_up"
    c = Suggestion.parse({"action": "constraint", "dep": "R", "op": ">=", "version": "4.4.0", "reason": "x"})
    assert (c.dep, c.op, c.version) == ("R", ">=", "4.4.0")
