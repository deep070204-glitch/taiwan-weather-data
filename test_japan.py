"""python3 -m unittest test_japan. The sample has the shape and the first values of Tokyo's files of 2027-01-02; the later values are made up."""
import copy, json, os, tempfile, unittest
from unittest import mock
from datetime import datetime, timedelta
import japan

START = datetime(2027, 1, 2, 6)
at = lambda h: (START + timedelta(hours=h)).strftime('%Y-%m-%dT%H:00:00+09:00')
TEMPS = [1, 5, 9, 10, 7, 4, 3, 2, 2, 5, 8, 8, 6, 4, 3]
NEAR = {'firstAreaCode': '130010', 'reportDateTime': '2027-01-02T05:00:00+09:00',
        'areaTimeSeries': {'timeDefines': [{'dateTime': at(3 * i), 'duration': 'PT3H'} for i in range(14)],
                           'weather': ['晴れ'] * 10 + ['くもり'] + ['晴れ'] * 3, 'wind': [{'direction': '南西', 'speed': 2, 'range': '3 5'}] * 14},
        'pointTimeSeries': {'timeDefines': [{'dateTime': at(3 * i)} for i in range(15)], 'temperature': TEMPS,
                            'maxTemperature': ['', '11', '11', '11'] + [''] * 11, 'minTemperature': [''] * 6 + ['1', '1'] + [''] * 7}}
DAYS = [f'2027-01-0{d}T00:00:00+09:00' for d in range(3, 10)]
A, S = {'area': {'code': '130010'}}, {'area': {'code': '44132'}}
FORECAST = [{'timeSeries': [{'timeDefines': ['2027-01-02T05:00:00+09:00', DAYS[0]], 'areas': [{**A, 'weatherCodes': ['100', '100']}]},
                            {'timeDefines': [at(0), at(6)], 'areas': [{**A, 'pops': ['0', '10']}]}]},
            {'timeSeries': [{'timeDefines': DAYS, 'areas': [{**A, 'weatherCodes': ['100', '101', '101', '101', '201', '218', '101'],
                                                             'pops': ['', '20', '20', '20', '30', '60', '20'], 'reliabilities': ['', '', 'A', 'A', 'B', 'C', 'A']}]},
                            {'timeDefines': DAYS, 'areas': [{**S, 'tempsMin': ['', '1', '3', '2', '2', '1', '0'], 'tempsMax': ['', '9', '11', '11', '10', '10', '9']}]}]}]
STATION = {'temp': [5.3, 0], 'humidity': [40, 0], 'wind': [2.1, 5], 'windDirection': [14, 0], 'precipitation1h': [0.0, 0]}
NOW = datetime.fromisoformat('2027-01-02T09:12:00+09:00').timestamp()


def build(near=NEAR, now=NOW):
    return japan.build('tokyo', near, FORECAST, STATION, '2027-01-02T09:10:00+09:00', now)


class Unchanged(unittest.TestCase):
    def test_every_temperature_is_the_agencys_own(self):
        f = build()
        self.assertEqual([s['temp'] for s in f['steps']], TEMPS[:14])
        self.assertEqual([s['ja'] for s in f['steps']], NEAR['areaTimeSeries']['weather'])
        self.assertEqual({s['hours'] for s in f['steps']}, {3})
        self.assertEqual(f['steps'][0]['wind'], [3, 5])

    def test_days_and_gaps(self):
        d = {x['date']: x for x in build()['days']}
        self.assertEqual((d['2027-01-02']['high'], d['2027-01-02']['low']), (11, None))  # not given, so not made up from the steps
        self.assertEqual((d['2027-01-03']['high'], d['2027-01-03']['low']), (None, 1))
        self.assertEqual((d['2027-01-04']['high'], d['2027-01-04']['low'], d['2027-01-04']['pop']), (9, 1, 20))
        self.assertEqual((d['2027-01-08']['code'], d['2027-01-08']['kind'], d['2027-01-08']['trust']), ('218', japan.CODES['218'][0], 'C'))

    def test_an_unknown_code_gets_no_words(self):
        self.assertEqual(japan.told(japan.CODES, '999'), {'kind': None, 'zh': None, 'en': None})

    def test_the_week_of_a_wider_area(self):
        forecast = copy.deepcopy(FORECAST)
        forecast[1]['timeSeries'][0]['areas'][0]['area'] = {'code': '130000', 'name': 'wide'}
        with mock.patch.dict(globals(), FORECAST=forecast):
            f = build()
        self.assertEqual(f['week_area'], 'wide')
        self.assertEqual(f['days'][3]['pop'], 20)

    def test_a_bad_measurement_is_left_out(self):
        n = build()['now']
        self.assertEqual((n['temp'], n['hum'], n['wind'], n['rain']), (5.3, 40, None, 0))

    def test_strange_files_are_refused(self):
        with self.assertRaises(ValueError):
            build(now=NOW + 86400)
        for spoil in (lambda n: n['areaTimeSeries']['weather'].pop(), lambda n: n.update(firstAreaCode='130020')):
            near = copy.deepcopy(NEAR)
            spoil(near)
            with self.assertRaises(ValueError):
                build(near)

    def test_last_file_stays_when_the_agency_is_silent(self):
        with tempfile.TemporaryDirectory() as old, tempfile.TemporaryDirectory() as new, mock.patch('japan.get', side_effect=OSError):
            open(os.path.join(old, 'japan-tokyo.json'), 'w').write('{"issued":"x"}')
            japan.main(old, new)
            self.assertEqual(os.listdir(new), ['japan-tokyo.json'])


if __name__ == '__main__':
    unittest.main()
