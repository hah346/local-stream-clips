import tempfile
from pathlib import Path
import unittest

from clip_factory import reference_edit
from twitch_chat import chat_context, parse_message


class TwitchChatTests(unittest.TestCase):
    def test_only_public_messages_for_configured_channel_are_read(self):
        line = '@tmi-sent-ts=123 :viewer!viewer@tmi.twitch.tv PRIVMSG #examplechannel :Как называется эта карта?'
        self.assertEqual(parse_message(line, 'examplechannel')['text'], 'Как называется эта карта?')
        self.assertIsNone(parse_message(line, 'another_channel'))
        self.assertIsNone(parse_message(line.replace('Как называется эта карта?', 'https://example.com'), 'examplechannel'))

    def test_reactions_are_kept_separate_from_the_message_on_the_card(self):
        messages = [{'offset': 1, 'text': 'Как называется эта карта?'},
                    {'offset': 6, 'text': 'ахаха'}, {'offset': 7, 'text': '😂'},
                    {'offset': 90, 'text': 'Сообщение из другой сцены'}]
        found, context = chat_context(messages, 0, 10)
        self.assertEqual(found['C1']['text'], messages[0]['text'])
        self.assertIn('{5: 2}', context)
        self.assertNotIn('другой сцены', context)

    def test_real_twitch_message_can_be_displayed_without_being_read_word_for_word(self):
        with tempfile.TemporaryDirectory() as folder:
            ass = Path(folder)/'chat.ass'
            clip = {'title':'Голос Стримера', 'reference_layout':'chat', 'chat_source':'twitch',
                    'chat_quote':'Как называется эта карта?'}
            layout, _, _ = reference_edit(ass, [{'text':'Да, только проснулся'}], clip, 12, [.7,.6,.3,.4], [0,0,.7,1], None)
            self.assertEqual(layout, 'chat')
            self.assertIn(clip['chat_quote'], ass.read_text(encoding='utf-8-sig'))
