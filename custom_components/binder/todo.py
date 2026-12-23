"""Reminders as to-do lists, one for each space."""

from __future__ import annotations

from datetime import date, datetime
from uuid import uuid4

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util, slugify

from . import BinderConfigEntry
from .client import BinderError
from .const import ACCESS_WRITE, DOMAIN
from .coordinator import StatusCoordinator
from .entity import BinderSpaceEntity
from .errors import translate

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BinderConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a list for each space."""
    async_add_entities(
        BinderTodo(entry.runtime_data.status, entry, space, "todo")
        for space in entry.runtime_data.status.data.spaces
    )


class BinderTodo(BinderSpaceEntity[StatusCoordinator], TodoListEntity):
    """What needs attention in a space. Completing an item marks it done."""

    @property
    def supported_features(self) -> TodoListEntityFeature:
        """Items can be made when the token may write."""
        features = TodoListEntityFeature.UPDATE_TODO_ITEM
        space = self.coordinator.data.spaces.get(self.space_id)
        if space and space["role"] in ACCESS_WRITE:
            features |= (
                TodoListEntityFeature.CREATE_TODO_ITEM
                | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
            )
        return features

    @property
    def todo_items(self) -> list[TodoItem]:
        """Return what is not done."""
        return [
            TodoItem(
                uid=reminder["id"],
                summary=reminder["title"],
                status=TodoItemStatus.NEEDS_ACTION,
                due=date.fromisoformat(reminder["date"]),
            )
            for reminder in self.coordinator.data.reminders
            if reminder["spaceId"] == self.space_id
        ]

    async def async_create_todo_item(self, item: TodoItem) -> None:
        """Make a record of the type reminder."""
        title = (item.summary or "").strip()[:200]
        if not title:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="title_needed"
            )
        due = item.due or dt_util.now().date()
        if isinstance(due, datetime):
            due = due.date()
        name = slugify(title, separator="-")[:60] or "reminder"
        try:
            await self.coordinator.client.create_document(
                self.space_id,
                {
                    "path": f"reminders/{name}-{uuid4().hex[:6]}.md",
                    "type": "reminder",
                    "title": title,
                    "fields": {"date": due.isoformat()},
                    "body": "",
                },
            )
        except BinderError as error:
            raise translate(error) from error
        await self.coordinator.async_request_refresh()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Mark done. Nothing else can be changed from here."""
        before = next((i for i in self.todo_items if i.uid == item.uid), None)
        if before is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_found"
            )
        if (
            item.status != TodoItemStatus.COMPLETED
            or item.summary != before.summary
            or item.due != before.due
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="only_done"
            )
        assert item.uid is not None
        try:
            await self.coordinator.client.finish_reminder(item.uid)
        except BinderError as error:
            raise translate(error) from error
        await self.coordinator.async_request_refresh()
