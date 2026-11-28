import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from teaching_assistant.drafts import DraftStore, PublicationService


class PublicationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DraftStore(Path(temp.name) / 'state.sqlite3')
        self.service = PublicationService(self.store, {('db', 'ИС-21')})
        self.body = dict(kind='assignment', course_id='db', group='ИС-21',
                         text='Задание', due_at='2026-12-06T18:00:00+09:00')
        self.service.save(self.body)

    def test_cancel_and_edit_invalidate_previous_confirmation(self):
        old = self.service.preview()['token']
        self.service.cancel()
        self.service.edit(' Дополнение')
        fresh = self.service.preview()['token']
        self.assertEqual(self.service.confirm(old)['status'], 'stale_confirmation')
        self.assertEqual(self.store.snapshot()['published_count'], 0)
        self.assertTrue(self.store.snapshot()['pending_confirmation'])
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.service.confirm, [fresh, fresh]))
        self.assertEqual(results[0]['publication_id'], results[1]['publication_id'])
        state = self.store.snapshot()
        self.assertEqual(state['published_count'], 1)
        self.assertEqual(state['publications'][0]['text'], 'Задание Дополнение')

    def test_model_cannot_publish_even_with_a_preview(self):
        self.service.preview()
        self.assertEqual(self.service.publish_from_chat()['status'], 'confirmation_required')
        self.assertEqual(self.store.snapshot()['published_count'], 0)

    def test_preview_uses_yakutsk_time_for_equivalent_deadline(self):
        self.service.save(dict(self.body, due_at='2026-12-06T09:00Z'))
        self.assertEqual(self.service.preview()['draft']['due_at'], self.body['due_at'])

    def test_wrong_course_group_and_review_cannot_be_published(self):
        with self.assertRaises(ValueError):
            self.service.save(dict(self.body, group='ПИ-22'))
        self.service.save(dict(self.body, kind='review'))
        self.assertEqual(self.service.preview()['status'], 'not_publishable')
        self.assertEqual(self.store.snapshot()['published_count'], 0)
