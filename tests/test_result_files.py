import tempfile,unittest
from pathlib import Path
from zipfile import ZipFile
from gateway.result_files import save_result_file,ResultFileError
PNG=b"\x89PNG\r\n\x1a\n"+b"offline"
MP4=b"\x00\x00\x00\x18ftypmp42"+b"offline"
class ResultTests(unittest.TestCase):
    def test_signature(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'incoming'
            p.write_bytes(PNG)
            out,mime=save_result_file(p,Path(d)/"job","image",2)
            self.assertEqual(mime,"image/png")
            self.assertEqual(out.read_bytes(),PNG)
            p.write_bytes(MP4)
            out,mime=save_result_file(p,Path(d)/"job","video",2)
            self.assertEqual(mime,"video/mp4")
    def test_archive(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'incoming'
            with ZipFile(p,'w') as z:z.writestr("ok/cat.png",PNG)
            out,mime=save_result_file(p,Path(d)/"job","image",2)
            self.assertEqual(mime,"application/zip")
            with ZipFile(p,'w') as z:z.writestr("../bad.png",PNG)
            with self.assertRaises(ResultFileError):save_result_file(p,Path(d)/"job","image",2)
    def test_wrong_kind(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'incoming';p.write_bytes(PNG)
            with self.assertRaises(ResultFileError):save_result_file(p,Path(d)/"job","video",2)
if __name__=="__main__":unittest.main()
