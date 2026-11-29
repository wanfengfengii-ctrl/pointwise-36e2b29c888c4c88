import unittest
from contextlib import ExitStack

from examples.demo import expect
from examples.viewing_fixture import dispatch, exhibition_workspace, prepare
from tests.support import signer_process


def revision_of(day, screen='A', picture='P'):
    return next(e['revision'] for e in day['entries']
                if (e['screen'], e['picture']) == (screen, picture))


class ViewingCase(unittest.TestCase):
    """Tests run against the viewing fixture, where P is reachable on both screens."""

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        workspace = self.stack.enter_context(exhibition_workspace())
        self.control = workspace['control']
        self.observer = workspace['observer']
        self.signer = workspace['signer']
        self.program_db = workspace['program_db']
        self.day = prepare(self.control)
        self.session = self.day['session']
        self.revision = self.day['revision']

    def dispatch(self, screen, picture, action, *, revision=None):
        return dispatch(self.control, self.day, screen, picture, action,
                        revision=revision if revision is not None else self.revision)

    def present(self, screen, action, status=200):
        return expect(self.control, '/present',
                      body={'screen': screen, 'action': action}, status=status)

    def show(self, screen, picture, action):
        self.dispatch(screen, picture, action)
        return self.present(screen, action)['presentation']

    def observe(self, screen, base=None):
        return expect(base or self.observer, '/observe',
                      query={'screen': screen})['sample']

    def start(self, viewing='V1', picture='P', revision=None, status=200):
        return expect(self.control, '/viewing/start', body={
            'viewing': viewing, 'session': self.session,
            'revision': revision if revision is not None else self.revision,
            'picture': picture,
        }, status=status)

    def finish(self, viewing='V1', status=200):
        return expect(self.control, '/viewing/finish',
                      body={'viewing': viewing}, status=status)

    def issue(self, viewing='V1', base=None, status=200):
        return expect(base or self.signer, '/viewing/issue',
                      body={'viewing': viewing}, status=status)


class ViewingStartTests(ViewingCase):
    def test_start_requires_a_live_page_on_one_screen(self):
        self.start(status=409)
        self.show('A', 'P', 'p-live')
        receipt = self.start()
        self.assertEqual(receipt, {'viewing': 'V1', 'session': self.session,
                                   'revision': self.revision, 'picture': 'P',
                                   'start': receipt['start']})
        self.assertIsInstance(receipt['start'], int)

    def test_same_number_same_params_replays_changed_params_conflict(self):
        self.show('A', 'P', 'p-live')
        first = self.start()
        self.assertEqual(self.start(), first)
        expect(self.control, '/viewing/start', body={
            'viewing': 'V1', 'session': self.session,
            'revision': self.revision, 'picture': 'X'}, status=409)
        expect(self.control, '/viewing/start', body={
            'viewing': 'V1', 'session': self.session,
            'revision': self.revision + 1, 'picture': 'P'}, status=409)
        # An unknown session is a 404, not a parameter conflict on the existing number.
        expect(self.control, '/viewing/start', body={
            'viewing': 'V1', 'session': 'absent',
            'revision': self.revision, 'picture': 'P'}, status=404)

    def test_only_one_active_order_at_a_time(self):
        self.show('A', 'P', 'p-live')
        self.start()
        self.start('V2', status=409)
        self.finish()
        next_receipt = self.start('V2')
        self.assertGreater(next_receipt['start'], 0)

    def test_dispatch_without_presentation_does_not_hold(self):
        self.show('A', 'P', 'a-p')
        self.show('B', 'R', 'b-r')
        self.dispatch('B', 'P', 'b-pending')  # dispatched, never presented
        self.start()
        self.dispatch('A', 'X', 'a-x')
        self.present('A', 'a-x', status=409)

    def test_concurrent_starts_leave_only_one_active_order(self):
        from concurrent.futures import ThreadPoolExecutor
        self.show('A', 'P', 'a-p')

        def begin(viewing):
            import json as _json
            from urllib.request import Request, build_opener
            from urllib.error import HTTPError
            body = _json.dumps({
                'viewing': viewing, 'session': self.session,
                'revision': self.revision, 'picture': 'P',
            }).encode()
            request = Request(self.control + '/viewing/start', data=body,
                              headers={'Content-Type': 'application/json'})
            try:
                with build_opener().open(request) as response:
                    return response.status
            except HTTPError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(begin, ('V1', 'V2')))
        self.assertEqual(sorted(statuses), [200, 409])
        # The winning order can finish; the loser never became active.
        winner = 'V1' if 200 == statuses[0] else 'V2'
        self.finish(winner)
        evidence = expect(self.observer, '/viewing/evidence',
                          query={'viewing': winner})
        self.assertIsNotNone(evidence['end'])


class ViewingProtectionTests(ViewingCase):
    def _open_viewing(self):
        self.show('A', 'P', 'a-p')
        self.show('B', 'R', 'b-r')
        self.start()

    def test_first_presentation_blocked_until_other_screen_catches(self):
        self._open_viewing()
        self.dispatch('B', 'P', 'b-p')
        self.dispatch('A', 'X', 'a-x')
        self.present('A', 'a-x', status=409)
        # Original face preserved and no receipt written for the rejected action.
        self.assertEqual(self.observe('A')['picture'], 'P')
        expect(self.control, '/receipt',
               query={'screen': 'A', 'action': 'a-x'}, status=404)
        # B actually catches the exact revision/page, then the original action retries.
        caught = self.present('B', 'b-p')['presentation']
        self.assertEqual((caught['revision'], caught['picture']),
                         (self.revision, 'P'))
        self.present('A', 'a-x')
        self.assertEqual(self.observe('A')['picture'], 'X')

    def test_same_artwork_other_revision_is_not_a_catch(self):
        self._open_viewing()
        self.dispatch('B', 'P', 'b-p')
        self.dispatch('A', 'X', 'a-x')
        # B presents P from a different revision (same original artwork p).
        self.dispatch('B', 'P', 'b-p-other', revision=self.day['other_revision'])
        self.present('B', 'b-p-other')
        self.present('A', 'a-x', status=409)
        # Exact revision on B finally lets A leave.
        self.present('B', 'b-p')
        self.present('A', 'a-x')
        self.assertEqual(self.observe('A')['picture'], 'X')

    def test_replay_old_receipt_does_not_change_face(self):
        self._open_viewing()
        replay = self.present('A', 'a-p')
        self.assertEqual(replay['presentation']['picture'], 'P')
        self.assertEqual(self.observe('A')['picture'], 'P')

    def test_reopen_blocked_for_sole_holder_but_readability_keeps_face(self):
        self._open_viewing()
        self.dispatch('B', 'P', 'b-p')
        self.present('B', 'b-p')
        self.dispatch('A', 'X', 'a-x')
        self.present('A', 'a-x')
        # B is now the sole screen showing the page.
        expect(self.control, '/device/reopen', body={'screen': 'B'}, status=409)
        expect(self.control, '/device/readability',
               body={'screen': 'B', 'readable': False})
        self.assertIsNone(self.observe('B'))
        expect(self.control, '/device/reopen', body={'screen': 'B'}, status=409)
        expect(self.control, '/device/readability',
               body={'screen': 'B', 'readable': True})
        self.assertEqual(self.observe('B')['picture'], 'P')

    def test_reopen_allowed_when_other_screen_holds_the_page(self):
        self._open_viewing()
        self.dispatch('B', 'P', 'b-p')
        self.present('B', 'b-p')
        # Both screens show P; reopening B is fine while A still holds it.
        expect(self.control, '/device/reopen', body={'screen': 'B'})
        self.assertIsNone(self.observe('B'))
        self.assertEqual(self.observe('A')['picture'], 'P')


class ViewingFinishAndEvidenceTests(ViewingCase):
    def _handoff(self):
        a_p = self.show('A', 'P', 'a-p')
        self.show('B', 'R', 'b-r')
        self.start()
        self.dispatch('B', 'P', 'b-p')
        b_p = self.present('B', 'b-p')['presentation']
        self.dispatch('A', 'X', 'a-x')
        self.present('A', 'a-x')
        finish = self.finish()
        return a_p, b_p, finish

    def test_finish_replay_unknown_and_evidence_chain(self):
        a_p, b_p, finish = self._handoff()
        self.assertLess(finish['start'], finish['end'])
        self.assertEqual(self.finish(), finish)
        self.finish('missing', status=404)
        evidence = expect(self.observer, '/viewing/evidence',
                          query={'viewing': 'V1'})
        self.assertEqual(evidence['start'], finish['start'])
        self.assertEqual(evidence['end'], finish['end'])
        self.assertEqual(
            [(s['screen'], s['occurrence']) for s in evidence['segments']],
            [('A', a_p['occurrence']), ('B', b_p['occurrence'])])
        for segment in evidence['segments']:
            self.assertEqual(segment['revision'], self.revision)
            self.assertEqual(segment['picture'], 'P')
            self.assertIn('artwork', segment)
            self.assertIn('action', segment)
        boundaries = [evidence['start']] + [s['to'] for s in evidence['segments']]
        self.assertEqual([s['from'] for s in evidence['segments']], boundaries[:-1])

    def test_evidence_for_active_order_has_no_segments(self):
        self.show('A', 'P', 'a-p')
        self.start()
        evidence = expect(self.observer, '/viewing/evidence',
                          query={'viewing': 'V1'})
        self.assertIsNone(evidence['end'])
        self.assertEqual(evidence['segments'], [])

    def test_unknown_viewing_evidence_is_404(self):
        expect(self.observer, '/viewing/evidence',
               query={'viewing': 'nope'}, status=404)

    def test_first_occurrence_does_not_cover_interval_after_it_left(self):
        # Both screens hold P, then B cycles P -> R -> P while A covers the gaps.
        self.show('A', 'P', 'a-p')
        self.show('B', 'R', 'b-r')
        self.start()
        first_b = self.show('B', 'P', 'b-p-one')
        self.show('A', 'X', 'a-x')          # B now covers the order
        self.show('A', 'P', 'a-p-back')     # A catches again
        self.show('B', 'R', 'b-r-middle')   # B leaves; its first P ends here
        second_b = self.show('B', 'P', 'b-p-two')
        self.show('A', 'X', 'a-x-again')    # B covers once more until finish
        self.finish()
        evidence = expect(self.observer, '/viewing/evidence',
                          query={'viewing': 'V1'})
        occurrences = [(s['screen'], s['occurrence']) for s in evidence['segments']]
        # The first B occurrence appears once and never spans its own R gap.
        self.assertEqual(occurrences.count(('B', first_b['occurrence'])), 1)
        self.assertIn(('B', second_b['occurrence']), occurrences)
        # Every adjacent boundary must meet.
        for earlier, later in zip(evidence['segments'], evidence['segments'][1:]):
            self.assertEqual(earlier['to'], later['from'])


class ViewingIssueTests(ViewingCase):
    def _finished_order(self):
        self.show('A', 'P', 'a-p')
        self.show('B', 'R', 'b-r')
        self.start()
        self.dispatch('B', 'P', 'b-p')
        self.present('B', 'b-p')
        self.finish()

    def test_pending_with_unreadable_observer_then_issued_and_replay(self):
        self._finished_order()
        # A separate signer process sharing the exhibition DB but pointed at a
        # dead observer port can only report pending; nothing is archived.
        import socket
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            dead = probe.getsockname()[1]
        with signer_process(self.program_db, f'http://127.0.0.1:{dead}') as (_, endpoint):
            self.assertEqual(
                expect(endpoint, '/viewing/issue', body={'viewing': 'V1'}),
                {'viewing': 'V1', 'state': 'pending', 'artifact': None})
        # The real signer reads the observer evidence and issues; replay is identical.
        issued = self.issue()
        self.assertEqual(issued['state'], 'issued')
        artifact = issued['artifact']
        self.assertEqual(artifact['number'], 'viewing:V1')
        self.assertEqual(artifact['viewing'], 'V1')
        self.assertEqual(artifact['picture'], 'P')
        self.assertLess(artifact['start'], artifact['end'])
        self.assertTrue(artifact['segments'])
        self.assertEqual(self.issue(), issued)

    def test_issues_even_after_both_screens_leave(self):
        self._finished_order()
        self.show('A', 'X', 'a-x-after')
        self.show('B', 'R', 'b-r-after')
        issued = self.issue()
        self.assertEqual(issued['state'], 'issued')
        chain = issued['artifact']['segments']
        self.assertEqual(chain[0]['from'], issued['artifact']['start'])
        self.assertEqual(chain[-1]['to'], issued['artifact']['end'])
        for earlier, later in zip(chain, chain[1:]):
            self.assertEqual(earlier['to'], later['from'])

    def test_issue_unknown_number_stays_pending(self):
        self.assertEqual(
            self.issue('never'),
            {'viewing': 'never', 'state': 'pending', 'artifact': None})

    def test_artifact_survives_signer_restart(self):
        self._finished_order()
        issued = self.issue()
        with signer_process(self.program_db, self.observer) as (_, endpoint):
            replayed = expect(endpoint, '/viewing/issue', body={'viewing': 'V1'})
        self.assertEqual(replayed, issued)
        self.assertEqual(replayed['artifact']['number'], 'viewing:V1')


class ViewingHttpTests(ViewingCase):
    def test_role_and_validation_rules(self):
        expect(self.observer, '/viewing/start', body={
            'viewing': 'V1', 'session': self.session,
            'revision': self.revision, 'picture': 'P'}, status=404)
        expect(self.observer, '/viewing/finish',
               body={'viewing': 'V1'}, status=404)
        expect(self.signer, '/viewing/start', body={
            'viewing': 'V1', 'session': self.session,
            'revision': self.revision, 'picture': 'P'}, status=404)
        expect(self.control, '/viewing/start',
               body={'viewing': 'V1'}, status=400)
        self.show('A', 'P', 'a-p')
        expect(self.control, '/viewing/start', body={
            'viewing': 'V1', 'session': self.session,
            'revision': 0, 'picture': 'P'}, status=422)
        expect(self.control, '/viewing/start', body={
            'viewing': 'V1', 'session': self.session,
            'revision': 1.5, 'picture': 'P'}, status=422)

    def test_normal_capture_closeout_and_retrieve_still_work(self):
        p = self.show('A', 'P', 'a-p')
        r = self.show('B', 'R', 'b-r')
        self.start()
        signed = expect(self.signer, '/capture', body={
            'capture': 'ordinary', 'left': 'A', 'right': 'B'})
        self.assertEqual(signed['state'], 'issued')
        self.finish()
        closed = expect(self.control, '/close', body={'session': self.session})
        manifest = expect(self.signer, '/retrieve',
                          query={'number': closed['number']})['closeout']
        self.assertIn(signed['artifact']['number'], manifest['signatures'])
        self.assertEqual(
            expect(self.signer, '/retrieve',
                   query={'number': signed['artifact']['number']})['artifact'],
            signed['artifact'])
        self.assertEqual(p['occurrence'],
                         signed['artifact']['origins'][0]['occurrence'])
        self.assertEqual(r['occurrence'],
                         signed['artifact']['origins'][1]['occurrence'])


class ViewingFixtureScenarioTest(ViewingCase):
    def test_shipped_fixture_scenario_passes(self):
        from examples.viewing_fixture import scenario
        result = scenario(self.control, self.observer, self.signer, self.day)
        self.assertEqual(result['artifact']['number'], 'viewing:V1')
        self.assertEqual(result['finish']['start'], result['start']['start'])
        self.assertGreaterEqual(len(result['artifact']['segments']), 3)