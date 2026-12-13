import json
import os
import shutil
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import HTTPServer

import upload


class TestImageSortPreferenceAPI(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.original_photos_dir = upload.PHOTOS_DIR
        upload.PHOTOS_DIR = self.test_dir
        self.server = HTTPServer(('127.0.0.1', 0), upload.UploadHandler)
        self.server_thread = threading.Thread(target=self.server.serve_forever)
        self.server_thread.start()
        self.connection = HTTPConnection('127.0.0.1', self.server.server_port)

    def tearDown(self):
        self.connection.close()
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join()
        upload.PHOTOS_DIR = self.original_photos_dir
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def request(self, method, body=None):
        encoded_body = json.dumps(body).encode('utf-8') if body is not None else None
        headers = {'Content-Type': 'application/json'} if encoded_body else {}
        self.connection.request(method, '/sort-preference', body=encoded_body, headers=headers)
        response = self.connection.getresponse()
        return response.status, json.loads(response.read().decode('utf-8'))

    def test_get_returns_default_sort_mode(self):
        status, data = self.request('GET')

        self.assertEqual(status, 200)
        self.assertEqual(data, {'ok': True, 'sort': 'newest'})

    def test_post_persists_shared_sort_mode(self):
        status, data = self.request('POST', {'sort': 'nameAsc'})

        self.assertEqual(status, 200)
        self.assertEqual(data, {'ok': True, 'sort': 'nameAsc'})
        self.assertEqual(self.request('GET'), (200, {'ok': True, 'sort': 'nameAsc'}))

    def test_post_rejects_unknown_sort_mode(self):
        for invalid_mode in ('random', ['nameAsc'], None):
            with self.subTest(sort=invalid_mode):
                status, data = self.request('POST', {'sort': invalid_mode})
                self.assertEqual(status, 400)
                self.assertIn('error', data)
        self.assertEqual(self.request('GET'), (200, {'ok': True, 'sort': 'newest'}))

    def test_get_reports_corrupt_saved_preference(self):
        preference_path = os.path.join(self.test_dir, upload.IMAGE_SORT_PREFERENCE_FILENAME)
        with open(preference_path, 'w', encoding='utf-8') as preference_file:
            preference_file.write('{invalid')

        status, data = self.request('GET')

        self.assertEqual(status, 500)
        self.assertIn('error', data)


if __name__ == '__main__':
    unittest.main()
