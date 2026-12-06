import tempfile
import unittest
from pathlib import Path

from sciencepdf.pipeline.v4.pipeline import process


def grid_pdf(path):
    drawing = b'20 20 160 120 re S 100 20 m 100 140 l S 20 80 m 180 80 l S\n'
    for x, y, text in [(40, 110, 'A'), (120, 110, 'B'), (40, 50, '1'), (120, 50, '2')]:
        drawing += f'BT /F1 14 Tf {x} {y} Td ({text}) Tj ET\n'.encode('ascii')
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 160] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               b'<< /Length %d >>\nstream\n' % len(drawing) + drawing + b'endstream']
    data = bytearray(b'%PDF-1.4\n')
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data += b'%d 0 obj\n' % i + obj + b'\nendobj\n'
    start = len(data)
    data += b'xref\n0 6\n0000000000 65535 f \n'
    for offset in offsets:
        data += b'%010d 00000 n \n' % offset
    data += b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % start
    path.write_bytes(data)


class Table(unittest.TestCase):
    def test_grid_cells_keep_regions_and_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pdf = root / 'grid.pdf'
            grid_pdf(pdf)
            _, data, _ = process(pdf, 1, root / 'out', mode='native')
            table, = (b for b in data['blocks'] if b['kind'] == 'table')
            self.assertEqual(table['rows'], [['A', 'B'], ['1', '2']])
            self.assertEqual(table['cells'][0][0], [20, 20, 100, 80])
            self.assertFalse(table['verification']['visual'])
