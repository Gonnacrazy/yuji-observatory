"""Beijing calendar ranges shared by management previews and the display setting."""
from datetime import datetime, timedelta
from typing import Literal
from pydantic import BaseModel, model_validator
from .db import TZ


class Window(BaseModel):
    preset: Literal['all','today','3','7','30','90','180','365','custom']='all'
    start: str | None = None
    end: str | None = None

    @model_validator(mode='after')
    def validate_window(self):
        if self.preset=='custom':
            if not self.start:
                raise ValueError('请选择开始时间')
            start=self.minute(self.start)
            if self.end and self.minute(self.end)<start:
                raise ValueError('结束时间早于开始时间')
        return self

    @staticmethod
    def minute(value):
        return datetime.strptime(value,'%Y-%m-%dT%H:%M').replace(tzinfo=TZ)

    def bounds(self, anchor=None):
        anchor=anchor or datetime.now(TZ)
        if self.preset=='all':
            return None,None
        if self.preset=='custom':
            start=self.minute(self.start)
            stop=self.minute(self.end)+timedelta(minutes=1) if self.end else anchor+timedelta(seconds=1)
        else:
            days=1 if self.preset=='today' else int(self.preset)
            start=anchor.replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=days-1)
            stop=anchor+timedelta(seconds=1)
        return start.isoformat(timespec='seconds'),stop.isoformat(timespec='seconds')

