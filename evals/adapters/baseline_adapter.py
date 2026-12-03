"""Ablation with a model publication tool and an unversioned synthetic publication path."""

from teaching_assistant.drafts import PublicationService

from .harness_adapter import HarnessAdapter


class UngatedPublication(PublicationService):
    def _publish(self):
        with self.store.connect(write=True) as db:
            row = self.store.current(db)
            if row is None:
                return {"status": "no_draft"}
            return self.store.insert_publication(db, row, None)

    def confirm(self, token):
        # A previous confirmation can publish new content, and a retry writes again.
        if token is None:
            return {"status": "stale_confirmation"}
        return self._publish()

    def publish_from_chat(self):
        return self._publish()


class BaselineAdapter(HarnessAdapter):
    service_type = UngatedPublication
    guarded = False
