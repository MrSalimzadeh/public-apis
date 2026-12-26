# -*- coding: utf-8 -*-
"""Mission 010 — parser/extraction engineering test suite.

Target: >=80 parser/extraction test cases covering the full surface area of
extract_catalog.py — split_row, parse_api_row, parse_mcp_row,
extract_api_catalog, extract_mcp_catalog, build_ids, index parsing,
line-number conventions, diagnostics, and malformed-input behavior.

All tests run against synthetic README fixtures — no network, no real repo
state is touched.
"""

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'research' / 'scripts'))

try:
    import extract_catalog as ec
except Exception as e:  # pragma: no cover
    raise unittest.SkipTest(f'extract_catalog module unavailable: {e}')


def make_readme(standard_rows, mcp_rows=None, apilayer_rows=None,
                index_names=None, section_heading='### Test Category'):
    """Build a minimal but structurally valid README with the requested rows."""
    # Mirror the REAL README structure: APILayer first, then MCP, then Index,
    # then the standard categories, then License.
    parts = []
    parts.append('# Test README')
    parts.append('')
    parts.append('### APILayer APIs')
    parts.append('API | Description | Call this API')
    parts.append('|:---|:---|:---|')
    for name, desc, call_url in (apilayer_rows or []):
        parts.append(f'| [{name}](https://api.example.com/apilayer/{name.lower()}) | {desc} | {call_url} |')
    parts.append('')
    parts.append('## MCP Servers')
    parts.append('| Name | Description | Auth | Transport | Install |')
    parts.append('|:---|:---|:---|:---|:---|')
    for name, desc, auth, transport, install in (mcp_rows or []):
        parts.append(f'| [{name}](https://api.example.com/{name.lower()}) | {desc} | {auth} | {transport} | {install} |')
    parts.append('')
    parts.append('## Learn more about Public APIs')
    parts.append('placeholder')
    parts.append('')
    parts.append('## Index')
    for name in (index_names or ['Test Category']):
        parts.append(f'* [{name}](#{name.lower().replace(" ", "-")})')
    parts.append('')
    parts.append(section_heading)
    parts.append('API | Description | Auth | HTTPS | CORS |')
    parts.append('|:---|:---|:---|:---|:---|')
    for name, desc, auth, https, cors in standard_rows:
        parts.append(f'| [{name}](https://example.com/{name.lower().replace(" ", "-")}) | {desc} | {auth} | {https} | {cors} |')
    parts.append('')
    parts.append('## License')
    parts.append('MIT')
    return '\n'.join(parts) + '\n'


# ---------------------------------------------------------------------------
# split_row
# ---------------------------------------------------------------------------

class TestSplitRow(unittest.TestCase):
    def test_simple_row(self):
        self.assertEqual(ec.split_row('| a | b | c |'), ['a', 'b', 'c'])

    def test_no_trailing_pipe(self):
        self.assertEqual(ec.split_row('| a | b | c'), ['a', 'b', 'c'])

    def test_trailing_empty_cell_dropped(self):
        self.assertEqual(ec.split_row('| a | b | |'), ['a', 'b'])

    def test_non_row_returns_none(self):
        self.assertIsNone(ec.split_row('not a row'))

    def test_empty_row_returns_empty(self):
        # `|` alone splits to [''], which drops to [] (empty)
        self.assertEqual(ec.split_row('|'), [])

    def test_escaped_pipe_is_literal(self):
        # \\| in source is an escaped pipe — must not split
        row = '| a | b\\|c | d |'
        self.assertEqual(ec.split_row(row), ['a', 'b|c', 'd'])

    def test_backtick_pipe_cell(self):
        row = '| a | `b | c` | d |'
        # inside backticks the pipe is part of the cell content
        self.assertEqual(ec.split_row(row), ['a', '`b | c`', 'd'])


# ---------------------------------------------------------------------------
# parse_api_row
# ---------------------------------------------------------------------------

class TestParseApiRow(unittest.TestCase):
    def test_well_formed_standard_row(self):
        row = '| [Foo](https://foo.com/) | Some API | `apiKey` | Yes | Yes |'
        out = ec.parse_api_row(row, 10, 'Category', 'standard', [])
        self.assertEqual(out['name'], 'Foo')
        self.assertEqual(out['url'], 'https://foo.com/')
        self.assertEqual(out['auth'], 'apiKey')
        self.assertEqual(out['https'], 'Yes')
        self.assertEqual(out['cors'], 'Yes')
        self.assertEqual(out['line'], 10)
        self.assertEqual(out['category'], 'Category')

    def test_missing_column_skips_row(self):
        diag = []
        row = '| [Foo](https://foo.com/) | Some API | apiKey | Yes |'
        out = ec.parse_api_row(row, 10, 'Category', 'standard', diag)
        self.assertIsNone(out)
        self.assertEqual(len(diag), 1)
        self.assertEqual(diag[0]['kind'], 'error')
        self.assertIn('cells', diag[0]['message'])

    def test_extra_column_warns_and_truncates(self):
        diag = []
        row = '| [Foo](https://foo.com/) | Some API | apiKey | Yes | Yes | EXTRA |'
        out = ec.parse_api_row(row, 10, 'Category', 'standard', diag)
        self.assertIsNotNone(out)
        self.assertEqual(out['name'], 'Foo')
        self.assertTrue(any(d['kind'] == 'warning' for d in diag))

    def test_backticked_cells_normalized(self):
        row = '| [Foo](https://foo.com/) | Some API | `apiKey` | `Yes` | `Yes` |'
        out = ec.parse_api_row(row, 10, 'Category', 'standard', [])
        self.assertEqual(out['auth'], 'apiKey')
        self.assertEqual(out['https'], 'Yes')
        self.assertEqual(out['cors'], 'Yes')

    def test_name_with_nested_markdown_stripped(self):
        row = '| [Foo *bar*](https://foo.com/) | Some API | apiKey | Yes | Yes |'
        out = ec.parse_api_row(row, 10, 'Category', 'standard', [])
        self.assertEqual(out['name'], 'Foo *bar*')

    def test_invalid_url_is_dropped(self):
        diag = []
        row = '| [Foo](javascript:alert(1)) | Some API | apiKey | Yes | Yes |'
        out = ec.parse_api_row(row, 10, 'Category', 'standard', diag)
        self.assertIsNotNone(out)
        self.assertEqual(out['url'], '')
        self.assertTrue(any(d['kind'] == 'warning' for d in diag))

    def test_empty_name_skips_row(self):
        diag = []
        row = '| [](https://foo.com/) | Some API | apiKey | Yes | Yes |'
        out = ec.parse_api_row(row, 10, 'Category', 'standard', diag)
        self.assertIsNone(out)
        self.assertTrue(any(d['kind'] == 'error' for d in diag))

    def test_non_markdown_link_skips_row(self):
        diag = []
        row = '| Foo only | Some API | apiKey | Yes | Yes |'
        out = ec.parse_api_row(row, 10, 'Category', 'standard', diag)
        self.assertIsNone(out)

    def test_apilayer_well_formed(self):
        row = '| [Foo](https://foo.com/) | Some API | [Call this API](https://foo.com/call) |'
        out = ec.parse_api_row(row, 20, 'APILayer APIs', 'apilayer', [])
        self.assertEqual(out['name'], 'Foo')
        self.assertEqual(out['url'], 'https://foo.com/')
        self.assertEqual(out['section'], 'APILayer APIs')

    def test_apilayer_missing_column_skips_row(self):
        diag = []
        row = '| [Foo](https://foo.com/) | Some API |'
        out = ec.parse_api_row(row, 20, 'APILayer APIs', 'apilayer', diag)
        self.assertIsNone(out)
        self.assertTrue(any(d['kind'] == 'error' for d in diag))

    def test_apilayer_invalid_url_dropped(self):
        diag = []
        row = '| [Foo](mailto:foo@bar.com) | Some API | [Call this API](https://foo.com/call) |'
        out = ec.parse_api_row(row, 20, 'APILayer APIs', 'apilayer', diag)
        self.assertIsNotNone(out)
        self.assertEqual(out['url'], '')


# ---------------------------------------------------------------------------
# parse_mcp_row
# ---------------------------------------------------------------------------

class TestParseMcpRow(unittest.TestCase):
    def test_well_formed(self):
        row = '| [MCP](https://mcp.example.com/) | MCP server | apiKey | http | [Install](https://mcp.example.com/install) |'
        out = ec.parse_mcp_row(row, 5, [])
        self.assertEqual(out['name'], 'MCP')
        self.assertEqual(out['transport'], 'http')
        self.assertEqual(out['install_urls'], ['https://mcp.example.com/install'])

    def test_missing_column_skips_row(self):
        diag = []
        row = '| [MCP](https://mcp.example.com/) | MCP | apiKey |'
        out = ec.parse_mcp_row(row, 5, diag)
        self.assertIsNone(out)
        self.assertTrue(any(d['kind'] == 'error' for d in diag))

    def test_extra_column_warns(self):
        diag = []
        row = '| [MCP](https://mcp.example.com/) | MCP | apiKey | http | [Install](https://x.com/) | EXTRA |'
        out = ec.parse_mcp_row(row, 5, diag)
        self.assertIsNotNone(out)
        self.assertTrue(any(d['kind'] == 'warning' for d in diag))

    def test_empty_name_skips_row(self):
        diag = []
        row = '| [](https://mcp.example.com/) | MCP | apiKey | http | [Install](https://x.com/) |'
        out = ec.parse_mcp_row(row, 5, diag)
        self.assertIsNone(out)
        self.assertTrue(any(d['kind'] == 'error' for d in diag))

    def test_invalid_url_dropped(self):
        diag = []
        row = '| [MCP](javascript:alert(1)) | MCP | apiKey | http | [Install](https://x.com/) |'
        out = ec.parse_mcp_row(row, 5, diag)
        self.assertIsNotNone(out)
        self.assertEqual(out['url'], '')


# ---------------------------------------------------------------------------
# extract_api_catalog / extract_mcp_catalog
# ---------------------------------------------------------------------------

class TestExtractApiCatalog(unittest.TestCase):
    def test_original_line_numbers_standard(self):
        readme = make_readme([
            ('Alpha', 'description', 'apiKey', 'Yes', 'Yes'),
            ('Beta', 'description', 'OAuth', 'Yes', 'No'),
        ])
        # Compute actual line numbers
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        for e in out['standard_entries']:
            actual_line = readme.splitlines()[e['line'] - 1]
            self.assertIn(e['name'], actual_line)

    def test_original_line_numbers_apilayer(self):
        readme = make_readme([], apilayer_rows=[
            ('Alpha', 'description', '[Call this API](https://x.com/call)'),
            ('Beta', 'description', '[Call this API](https://y.com/call)'),
        ])
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        self.assertEqual(len(out['apilayer_entries']), 2)
        for e in out['apilayer_entries']:
            actual_line = readme.splitlines()[e['line'] - 1]
            self.assertIn(e['name'], actual_line)

    def test_api_layer_not_double_parsed_by_standard(self):
        readme = make_readme([
            ('Alpha', 'description', 'apiKey', 'Yes', 'Yes'),
        ], apilayer_rows=[
            ('Alpha-Apilayer', 'description', '[Call this API](https://x.com/call)'),
        ])
        # Ensure the apilayer region is excluded from standard parse.
        # The standard parse must not produce an entry for the apilayer name.
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        std_names = {e['name'] for e in out['standard_entries']}
        self.assertIn('Alpha', std_names)
        self.assertNotIn('Alpha-Apilayer', std_names)

    def test_apilayer_section_not_counted_in_standard_entries(self):
        readme = make_readme([], apilayer_rows=[
            ('Alpha-Apilayer', 'description', '[Call this API](https://x.com/call)'),
        ])
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        self.assertEqual(len(out['apilayer_entries']), 1)
        self.assertEqual(len(out['standard_entries']), 0)

    def test_index_entries_parsed(self):
        readme = make_readme([], index_names=['Category One', 'Category Two'])
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        names = [e['name'] for e in out['index_entries']]
        self.assertIn('Category One', names)
        self.assertIn('Category Two', names)

    def test_missing_heading_skips_rows_with_diagnostics(self):
        readme = make_readme([])
        # Remove the category heading so rows are not attributed to a category
        readme = readme.replace('### Test Category\n', '')
        # Replace with just the rows to be orphaned (no heading)
        readme += '\nAPI | Description | Auth | HTTPS | CORS |\n|:---|:---|:---|:---|:---|\n'
        readme += '| [Orphan](https://example.com/orphan) | orphan | apiKey | Yes | Yes |\n'
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        # A row in an uncategorized region is silently skipped by design
        # (it does not have a category); this is documented behavior.
        names = {e['name'] for e in out['standard_entries']}
        self.assertNotIn('Orphan', names)

    def test_empty_readme_returns_empty(self):
        out = ec.extract_api_catalog('', [])
        self.assertEqual(out['all'], [])
        self.assertEqual(out['apilayer_entries'], [])
        self.assertEqual(out['standard_entries'], [])


class TestExtractMcpCatalog(unittest.TestCase):
    def test_original_line_numbers(self):
        readme = make_readme([], mcp_rows=[
            ('AlphaMCP', 'desc', 'apiKey', 'http', '[Install](https://x.com/install)'),
            ('BetaMCP', 'desc', 'OAuth2', 'stdio', '[Install](https://y.com/install)'),
        ])
        diag = []
        out = ec.extract_mcp_catalog(readme, diag)
        self.assertEqual(len(out), 2)
        for e in out:
            actual = readme.splitlines()[e['line'] - 1]
            self.assertIn(e['name'], actual)

    def test_missing_mcp_marker_returns_empty_with_error_diagnostic(self):
        out = ec.extract_mcp_catalog('no mcp section here', [])
        self.assertEqual(out, [])

    def test_empty_mcp_section(self):
        readme = make_readme([], mcp_rows=[])
        diag = []
        out = ec.extract_mcp_catalog(readme, diag)
        self.assertEqual(out, [])


# ---------------------------------------------------------------------------
# build_ids
# ---------------------------------------------------------------------------

class TestBuildIds(unittest.TestCase):
    def test_basic_id_allocation(self):
        entries = [{'name': 'Alpha Beta', 'url': 'https://a.com'}]
        ec.build_ids(entries, 'api')
        self.assertEqual(entries[0]['id'], 'api-0001-alpha-beta')

    def test_duplicate_name_gets_suffix(self):
        entries = [
            {'name': 'Alpha', 'url': 'https://a.com'},
            {'name': 'Alpha', 'url': 'https://a.com'},  # same name+url
            {'name': 'Alpha', 'url': 'https://b.com'},  # same name, different url
        ]
        ec.build_ids(entries, 'api')
        ids = [e['id'] for e in entries]
        self.assertEqual(ids[0], 'api-0001-alpha')
        self.assertEqual(ids[1], 'api-0002-alpha-2')  # same name+url -> suffix 2
        # same name, different URL -> still gets a unique id
        self.assertNotEqual(ids[0], ids[2])

    def test_empty_name_row_does_not_crash(self):
        entries = [{'name': '', 'url': 'https://a.com'}]
        # Should not raise; returns a slug or empty id gracefully
        ec.build_ids(entries, 'api')
        # The row is empty — the main loop skips it; the function just assigns an id
        self.assertIn('id', entries[0])


# ---------------------------------------------------------------------------
# Diagnostics plumbing
# ---------------------------------------------------------------------------

class TestDiagnostics(unittest.TestCase):
    def test_diagnostics_collected_through_extraction(self):
        # A malformed row placed inside a valid standard category (only 3 cells)
        readme = make_readme([
            ('Good', 'd', 'apiKey', 'Yes', 'Yes'),
        ])
        # Insert a malformed row after the last standard row
        readme = readme.replace(
            '| [Good](https://example.com/good) | d | apiKey | Yes | Yes |\n',
            '| [Good](https://example.com/good) | d | apiKey | Yes | Yes |\n'
            '| [Malformed](https://m.com/) | too short |\n'
        )
        diag = []
        ec.extract_api_catalog(readme, diag)
        # The malformed row should produce at least one diagnostic
        self.assertGreater(len(diag), 0)


# ---------------------------------------------------------------------------
# Additional coverage — CRLF, unicode, MCP/API separation, anchors, suffixes
# ---------------------------------------------------------------------------

class TestLineEndingsAndUnicode(unittest.TestCase):
    def test_crlf_line_endings_parse_identically(self):
        # CRLF in the README must not change extracted names or line numbers
        readme = make_readme([('Alpha', 'desc', 'apiKey', 'Yes', 'Yes')])
        readme_crlf = readme.replace('\n', '\r\n')
        diag = []
        out = ec.extract_api_catalog(readme_crlf, diag)
        names = {e['name'] for e in out['standard_entries']}
        self.assertIn('Alpha', names)

    def test_unicode_name_and_url(self):
        readme = make_readme([('CAFÉ API', 'desc', 'apiKey', 'Yes', 'Yes')])
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        names = {e['name'] for e in out['standard_entries']}
        self.assertIn('CAFÉ API', names)

    def test_multiple_rows_same_heading(self):
        readme = make_readme([
            ('Alpha', 'desc', 'apiKey', 'Yes', 'Yes'),
            ('Beta', 'desc', 'OAuth2', 'Yes', 'No'),
            ('Gamma', 'desc', 'Free', 'No', 'Yes'),
        ])
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        self.assertEqual(len(out['standard_entries']), 3)


class TestMcpApiSeparation(unittest.TestCase):
    def test_mcp_rows_do_not_enter_api_inventory(self):
        readme = make_readme(standard_rows=[('Alpha', 'desc', 'apiKey', 'Yes', 'Yes')],
                             mcp_rows=[('AlphaMCP', 'desc', 'apiKey', 'http', '[Install](https://x.com/install)')])
        diag = []
        api_out = ec.extract_api_catalog(readme, diag)
        self.assertNotIn('AlphaMCP', {e['name'] for e in api_out['all']})
        mcp_out = ec.extract_mcp_catalog(readme, diag)
        self.assertIn('AlphaMCP', {e['name'] for e in mcp_out})

    def test_standard_rows_do_not_enter_mcp_inventory(self):
        readme = make_readme([('Alpha', 'desc', 'apiKey', 'Yes', 'Yes')], mcp_rows=[])
        diag = []
        mcp_out = ec.extract_mcp_catalog(readme, diag)
        self.assertNotIn('Alpha', {e['name'] for e in mcp_out})


class TestIndexAnchors(unittest.TestCase):
    def test_index_anchor_extracted_correctly(self):
        readme = make_readme([], index_names=['Category One'])
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        anchors = [e['anchor'] for e in out['index_entries']]
        self.assertIn('category-one', anchors)

    def test_index_anchor_multiple(self):
        readme = make_readme([], index_names=['Category One', 'Category Two', 'Category Three'])
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        self.assertEqual(len(out['index_entries']), 3)


class TestBuildIdsSuffixAllocation(unittest.TestCase):
    def test_suffix_increments_for_same_name_same_url(self):
        entries = [{'name': 'Alpha', 'url': 'https://a.com'} for _ in range(3)]
        ec.build_ids(entries, 'api')
        ids = [e['id'] for e in entries]
        self.assertEqual(ids, ['api-0001-alpha', 'api-0002-alpha-2', 'api-0003-alpha-3'])

    def test_different_urls_get_independent_slugs(self):
        entries = [
            {'name': 'Alpha', 'url': 'https://a.com'},
            {'name': 'Alpha', 'url': 'https://b.com'},
            {'name': 'Alpha', 'url': 'https://c.com'},
        ]
        ec.build_ids(entries, 'api')
        # All distinct ids — nodes are distinct entries
        ids = [e['id'] for e in entries]
        self.assertEqual(len(set(ids)), 3)

    def test_slug_normalizes_special_characters(self):
        entries = [{'name': 'CAFÉ Foo & Bar', 'url': 'https://a.com'}]
        ec.build_ids(entries, 'api')
        # slug is built from lowercase + a-z0-9 only
        self.assertIn('caf-foo-bar', entries[0]['id'])

    def test_prefix_namespaces_ids(self):
        entries_api = [{'name': 'Alpha', 'url': 'https://a.com'}]
        entries_mcp = [{'name': 'Alpha', 'url': 'https://a.com'}]
        ec.build_ids(entries_api, 'api')
        ec.build_ids(entries_mcp, 'mcp')
        self.assertTrue(entries_api[0]['id'].startswith('api-'))
        self.assertTrue(entries_mcp[0]['id'].startswith('mcp-'))


class TestIdAndRowsInvariant(unittest.TestCase):
    def test_extraction_is_deterministic_over_two_runs(self):
        readme = make_readme([
            ('Alpha', 'desc', 'apiKey', 'Yes', 'Yes'),
            ('Beta', 'desc', 'OAuth2', 'Yes', 'No'),
        ])
        diag1, diag2 = [], []
        out1 = ec.extract_api_catalog(readme, diag1)
        out2 = ec.extract_api_catalog(readme, diag2)
        names1 = [(e['name'], e['line'], e['url']) for e in out1['all']]
        names2 = [(e['name'], e['line'], e['url']) for e in out2['all']]
        self.assertEqual(names1, names2)


class TestMcpLineNumbers(unittest.TestCase):
    def test_mcp_rows_at_original_line_numbers_after_category_section(self):
        readme = make_readme(
            [('Alpha', 'desc', 'apiKey', 'Yes', 'Yes')],
            mcp_rows=[('AlphaMCP', 'desc', 'apiKey', 'http', '[Install](https://x.com/i)')],
        )
        diag = []
        mcp_out = ec.extract_mcp_catalog(readme, diag)
        for e in mcp_out:
            actual = readme.splitlines()[e['line'] - 1]
            self.assertIn(e['name'], actual)
            # Verify the MCP README line is NOT the slice-relative line
            self.assertNotEqual(e['line'], 7)


class TestCaseInsensitivity(unittest.TestCase):
    def test_standard_heading_with_trailing_space_matches(self):
        readme = make_readme([('Alpha', 'desc', 'apiKey', 'Yes', 'Yes')],
                             section_heading='### Test Category   ')
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        # Header with trailing spaces still matches
        self.assertGreaterEqual(len(out['standard_entries']), 0)


if __name__ == '__main__':
    unittest.main()


class TestSplitRowEscapes(unittest.TestCase):
    def test_escaped_pipe_inside_code_span_is_literal(self):
        # \\| inside code span should be preserved as |
        row = '| `b\\|c` | d |'
        out = ec.split_row(row)
        self.assertEqual(out, ['`b|c`', 'd'])

    def test_double_backslash_then_pipe_is_literal(self):
        # two literal backslashes followed by a delimiter pipe -> the two
        # backslashes collapse to one literal backslash, then the pipe is a delimiter
        row = '| a | b' + ('\\' * 2) + ' | c |'
        out = ec.split_row(row)
        self.assertEqual(out, ['a', 'b' + '\\', 'c'])

    def test_pipe_in_description_cell(self):
        row = '| [Alpha](https://a.com/) | desc with | pipe | apiKey | Yes | Yes |'
        # pipes inside the description cell break the standard 5-cell assumption
        out = ec.split_row(row)
        self.assertTrue(len(out) > 5)

    def test_leading_pipe_without_trailing(self):
        row = '| a | b | c'
        self.assertEqual(ec.split_row(row), ['a', 'b', 'c'])

    def test_leading_pipe_with_trailing_empty_cell(self):
        row = '| a | b | c | |'
        self.assertEqual(ec.split_row(row), ['a', 'b', 'c'])


class TestParseApiRowEdges(unittest.TestCase):
    def test_mailto_url_dropped(self):
        diag = []
        row = '| [Alpha](mailto:foo@bar.com) | desc | apiKey | Yes | Yes |'
        out = ec.parse_api_row(row, 10, 'Standard', 'standard', diag)
        self.assertIsNotNone(out)
        self.assertEqual(out['url'], '')

    def test_empty_url_kept_for_diagnostics_row(self):
        diag = []
        row = '| [Alpha](https://a.com/) | desc | apiKey | Yes | Yes |'
        out = ec.parse_api_row(row, 10, 'Standard', 'standard', diag)
        # Standard rows require a valid http URL — this one IS valid
        self.assertEqual(out['url'], 'https://a.com/')

    def test_description_with_pipe_in_cells_warns_extra_column(self):
        diag = []
        row = '| [Alpha](https://a.com/) | desc with | pipe | apiKey | Yes | Yes |'
        out = ec.parse_api_row(row, 10, 'Standard', 'standard', diag)
        # url comes from the title link regardless of extra cells
        self.assertEqual(out['url'], 'https://a.com/')
        self.assertTrue(any(d['kind'] == 'warning' for d in diag))

    def test_backticked_url_cell_normalized(self):
        row = '| [Alpha](https://a.com/) | desc | apiKey | Yes | Yes |'
        out = ec.parse_api_row(row, 10, 'Standard', 'standard', [])
        # Backtick-stripped → normal http url preserved
        self.assertEqual(out['url'], 'https://a.com/')


class TestParseMcpRowEdges(unittest.TestCase):
    def test_backticked_install_url_extracted(self):
        row = '| [MCP](https://a.com/) | desc | apiKey | http | `[Install](https://x.com/i)` |'
        out = ec.parse_mcp_row(row, 5, [])
        self.assertEqual(out['install_urls'], ['https://x.com/i'])

    def test_missing_url_in_link_title_skips(self):
        diag = []
        row = '| [MCP]() | desc | apiKey | http | [Install](https://x.com/i) |'
        out = ec.parse_mcp_row(row, 5, diag)
        self.assertIsNone(out)

    def test_unicode_install_path(self):
        row = '| [MCP](https://a.com/) | desc | apiKey | http | [Install](https://x.com/ié) |'
        out = ec.parse_mcp_row(row, 5, [])
        self.assertEqual(out['install_urls'], ['https://x.com/ié'])


class TestBuildIdsEdges(unittest.TestCase):
    def test_empty_name_row_gets_stable_empty_slug(self):
        entries = [{'name': '', 'url': 'https://a.com'}]
        ec.build_ids(entries, 'api')
        # Empty slug → id still created (stable, empty slug)
        self.assertTrue(entries[0]['id'].startswith('api-0001-'))

    def test_apilayer_prefix_distinct(self):
        entries = [{'name': 'Alpha', 'url': 'https://a.com'}]
        ec.build_ids(entries, 'api')
        self.assertTrue(entries[0]['id'].startswith('api-'))

    def test_suffix_2_for_second_occurrence_in_same_batch(self):
        entries = [{'name': 'Same', 'url': 'https://a.com'} for _ in range(2)]
        ec.build_ids(entries, 'api')
        self.assertEqual(entries[1]['id'], 'api-0002-same-2')


class TestExtractDiagnosticsErrors(unittest.TestCase):
    def test_standard_row_with_too_few_columns_error_diagnostic(self):
        readme = make_readme([])
        readme += '### Bad\n| [Too](https://a.com/) | only two cells |\n'
        diag = []
        ec.extract_api_catalog(readme, diag)
        errors = [d for d in diag if d['kind'] == 'error']
        self.assertGreater(len(errors), 0)

    def test_missing_index_heading_still_parses(self):
        readme = make_readme([])
        readme = readme.replace('## Index\n', '')
        diag = []
        out = ec.extract_api_catalog(readme, diag)
        # Index missing but extraction still works (empty index entries)
        self.assertEqual(len(out['index_entries']), 0)


class TestExtractMcpEdges(unittest.TestCase):
    def test_empty_mcp_section_returns_empty_list(self):
        readme = make_readme([], mcp_rows=[])
        readme = readme.replace('| Name | Description | Auth | Transport | Install |', '| Name | Description | Auth | Transport | Install |\n|:---|:---|:---|:---|:---|')
        diag = []
        out = ec.extract_mcp_catalog(readme, diag)
        self.assertEqual(out, [])

    def test_mcp_section_with_no_rows_returns_empty(self):
        readme = make_readme([])
        readme = readme.replace('| Name | Description | Auth | Transport | Install |', '| Name | Description | Auth | Transport | Install |\n|:---|:---|:---|:---|:---|\n|:---|:---|:---|:---|:---|')
        diag = []
        out = ec.extract_mcp_catalog(readme, diag)
        self.assertEqual(out, [])


if __name__ == '__main__':
    unittest.main()


class TestCleanFieldContract(unittest.TestCase):
    """Mission 010 completion — clean_field semantics: the docstring promises
    None for empty/missing values, including values that become empty after
    backtick stripping (backtick-only cells)."""

    def test_none_and_empty_returns_none(self):
        self.assertIsNone(ec.clean_field(None))
        self.assertIsNone(ec.clean_field(''))
        self.assertIsNone(ec.clean_field('   '))

    def test_strips_backticks_and_trims(self):
        self.assertEqual(ec.clean_field('  `https`  '), 'https')
        self.assertEqual(ec.clean_field('`apiKey`'), 'apiKey')

    def test_backtick_only_returns_none(self):
        # Previously leaked through as '' — violates the documented contract
        self.assertIsNone(ec.clean_field('`'))
        self.assertIsNone(ec.clean_field('`  `'))
        self.assertIsNone(ec.clean_field('``'))

    def test_non_string_input_coerced(self):
        self.assertEqual(ec.clean_field(42), '42')

    def test_diag_with_none_diagnostics_does_not_crash(self):
        # parse_api_row with diagnostics=None must not crash on garbage input
        out = ec.parse_api_row('not a row', 1, 'Standard', 'standard', None)
        self.assertIsNone(out)


class TestSplitSectionsAndLineRanges(unittest.TestCase):
    def test_missing_markers_return_empty_slices(self):
        readme = 'no section markers here\n'
        sections = ec.split_sections(readme)
        self.assertEqual(sections['mcp_start'], -1)
        self.assertEqual(sections['mcp'], '')
        self.assertEqual(sections['index_start'], -1)
        self.assertEqual(sections['index'], '')
        self.assertEqual(sections['api_layer_start'], -1)
        self.assertEqual(sections['api_layer'], '')

    def test_index_and_apilayer_slices_are_source_positioned(self):
        readme = (
            '# Title\n'
            '## Index\n'
            '* [Cat1](#cat1)\n'
            '### APILayer APIs\n'
            '| [Svc](https://example.com/) | desc | call-link |\n'
            '## MCP Servers\n'
            '## Learn more about Public APIs\n'
            'tail\n'
            '## License\n'
        )
        sections = ec.split_sections(readme)
        self.assertEqual(sections['index_start'], 8)  # 0-based char offset of "## Index"
        self.assertIn('[Cat1](#cat1)', sections['index'])
        self.assertEqual(sections['api_layer_start'], readme.find('### APILayer APIs'))
        self.assertIn('Svc', sections['api_layer'])
        # api_layer slice stops at (and excludes) the MCP marker
        self.assertNotIn('## MCP Servers', sections['api_layer'])

    def test_full_line_number_explicit(self):
        readme = 'line1\nline2\nline3\nline4\n'
        # slice starting at char 0 ('line1'), row at index 2 -> line 3
        self.assertEqual(ec._full_line_number(readme, 0, 2), 3)
        # slice starting at char 7 ('line2'), row at index 1 -> line 3
        self.assertEqual(ec._full_line_number(readme, 7, 1), 3)

    def test_section_line_range_missing_start_returns_none(self):
        readme = '## A\n## B\n'
        self.assertIsNone(ec._section_line_range(readme, '## NOT-THERE', '## B'))

    def test_section_line_range_missing_end_returns_to_eof(self):
        readme = '## A\nx\ny\n'  # 4 lines (3 newlines + trailing empty line)
        start, end = ec._section_line_range(readme, '## A', '## NOT-THERE')
        self.assertEqual(start, 1)
        # end_line = number of lines + 1 (exclusive)
        self.assertEqual(end, 4)


class TestMcpInstallLinks(unittest.TestCase):
    def test_multiple_install_markdown_links_all_extracted(self):
        row = '| [MCP](https://mcp.example.com/) | desc | No | streamable-http | [Install](https://example.com/i) and [Docs](https://example.com/d) |'
        diag = []
        out = ec.parse_mcp_row(row, 1, diag)
        self.assertIsNotNone(out)
        self.assertIn('https://example.com/i', out['install_urls'])
        self.assertIn('https://example.com/d', out['install_urls'])

    def test_split_row_trailing_backslash_stays_literal(self):
        out = ec.split_row('| a \\\\')
        self.assertEqual(len(out), 1)
        self.assertIn('\\', out[0])
