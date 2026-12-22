from configurator.models import MetadataEnumeration, MetadataEnumerationValue


class EnumerationService:
    def get(self, identifier):
        return MetadataEnumeration.objects.get(identifier=identifier)

    def get_values(self, identifier):
        return MetadataEnumerationValue.objects.filter(
            enumeration__identifier=identifier,
            is_active=True,
        ).order_by("sort_order", "id")

    def get_value(self, enumeration_identifier, value_identifier):
        return MetadataEnumerationValue.objects.get(
            enumeration__identifier=enumeration_identifier,
            identifier=value_identifier,
        )

    def get_choices(self, identifier):
        return [
            (str(value.pk), value.synonym or value.identifier)
            for value in self.get_values(identifier)
        ]


enumeration_service = EnumerationService()
