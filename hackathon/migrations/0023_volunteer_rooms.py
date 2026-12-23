"""Every volunteer keeps the rooms they look after."""

from django.db import migrations

ROOMS = """
INSERT INTO hackathon_room_volunteers (room_id, eventjob_id)
SELECT old.room_id, job.id
FROM hackathon_volunteer_rooms old
JOIN hackathon_volunteer volunteer ON volunteer.id = old.volunteer_id
JOIN access_eventjob job ON job.event_id = volunteer.event_id AND job.person_id = volunteer.person_id AND job.job = 'volunteer'
"""


class Migration(migrations.Migration):

    dependencies = [("hackathon", "0022_organisers_and_volunteers_are_jobs")]

    operations = [migrations.RunSQL(ROOMS, migrations.RunSQL.noop)]
