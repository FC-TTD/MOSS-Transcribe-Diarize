"""Original integration points used by shared SCR/REC scripts and panels.

These checks supplement browser interactions. If a component is replaced, migrate
its consumers and the corresponding interaction tests in the same change.
"""
from html.parser import HTMLParser
from pathlib import Path
from collections import Counter

SITE = Path(__file__).resolve().parents[1] / 'dialogue_cue' / 'site'


class MountedControls(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = Counter()

    def handle_starttag(self, tag, attrs):
        control_id = dict(attrs).get('id')
        if control_id:
            self.ids[control_id] += 1


def test_original_review_controls_are_still_mounted_once():
    panels = {
        'trial21412/scr-workspace.html': """
            projects addprojects addtasks open openSharedScript editScrSettings
            mediaEntry taskReviewExport submitImport submitEpisodes sharedMediaChoices
            importScript importVideo importAudio importScenario singleSettings singleSubmit
            taskBoard viewBoard projectBoard boardNotify pinVersion candidateReview
            reviewSettings reviewSettingsDialog reviewInputs enterReview reviewSummary
            flowChoices flowEdit flowDefault flowStrip soundStrip tasks
        """,
        'trial21412/document.html': """
            backProjects sourceMedia openVideoWindow timingSettingsToggle docRange
            mediaChapters reviewDivider reviewView castView workbenchPreview submitEdition
            submittedFile structureUndo recExportStaging scriptSheet scheduleEdition
            scheduleWord dialogueReview scrDocumentReview scrReviewDetail scrCastPlaceholder
            sourceReview qcReviewFiles qcAudioSource qcVideoSource trackRole trackWords
        """,
        'index.html': """
            batchExport projectHistory mediaRange reviewWords reviewNote role
            undo manuscript manuscriptText marginNotes
        """,
    }
    for path, required in panels.items():
        controls = MountedControls()
        html = (SITE / path).read_text()
        controls.feed(html)
        if path == 'trial21412/document.html':
            # The track editor is created at runtime from this HTML fragment.
            controls.feed(html.split("trackPanel.innerHTML='", 1)[1].split("'", 1)[0])
        wrong = {name: controls.ids[name] for name in required.split() if controls.ids[name] != 1}
        assert not wrong, (path, wrong)


def test_audio_video_flow_order_and_label():
    import re
    html=(SITE/'trial21412/scr-workspace.html').read_text()
    choices=[('foreign','外语片译制'),('original','中文片配音'),('video','音视频转文档')]
    for field in ['flowChoices','flowOptions']:
        group=html.split('id="'+field+'"',1)[1].split('</div>',1)[0]
        assert re.findall(r'data-kind="(\w+)">.*?<strong>([^<]+)</strong><small>[^<]+</small></span></button>',group,re.S)==choices
    selector=html.split('id="importScenario"',1)[1].split('</select>',1)[0]
    assert re.findall(r'<option value="(\w+)">([^<]+)</option>',selector)==choices


def test_project_support_stays_in_existing_controls():
    for page in ['scr-workspace.html','document.html']:
        controls=MountedControls()
        controls.feed((SITE/'trial21412'/page).read_text())
        assert not set(controls.ids).intersection({'activityBar','activityOpen','seriesOpen','seriesLink','seriesPanel','clueForm'})
