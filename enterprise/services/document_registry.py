from dataclasses import dataclass

from django.urls import reverse

from configurator.models import DocumentFieldMetadata, DocumentInstance, DocumentMetadata


@dataclass(frozen=True)
class DocumentRegistryEntry:
    metadata: DocumentMetadata
    model: type
    create_url: str

    def edit_url(self, object_id):
        return reverse(
            "enterprise:document_instance_detail",
            kwargs={"metadata_identifier": self.metadata.identifier, "pk": object_id},
        )

    @property
    def fields(self):
        return self.metadata.fields.order_by("section", "position", "id")


class DocumentRegistry:
    def get(self, metadata_identifier):
        metadata = DocumentMetadata.objects.get(identifier=metadata_identifier)
        return self.entry_for(metadata)

    def entry_for(self, metadata):
        return DocumentRegistryEntry(
            metadata=metadata,
            model=DocumentInstance,
            create_url=reverse("enterprise:document_instance_create", kwargs={"metadata_identifier": metadata.identifier}),
        )

    def available_for_user(self, user, queryset=None):
        queryset = queryset or DocumentMetadata.objects.all()
        return [metadata for metadata in queryset.order_by("identifier") if self.user_can_view(user, metadata)]

    def user_can_view(self, user, metadata):
        if not getattr(user, "is_authenticated", False):
            return False
        permission = "configurator.view_documentinstance"
        return user.has_perm(permission) or user.has_perm("configurator.access_configurator") or user.is_superuser

    def user_can_create(self, user, metadata):
        if not getattr(user, "is_authenticated", False):
            return False
        permission = "configurator.add_documentinstance"
        return user.has_perm(permission) or user.has_perm("configurator.access_configurator") or user.is_superuser


document_registry = DocumentRegistry()
