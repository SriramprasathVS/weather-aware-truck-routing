"""Stateless DRF API views for health checks and route weather risk analysis."""

from rest_framework import serializers, status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .services import analyze_routes, parse_departure_time


class LocationSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    lat = serializers.FloatField(min_value=-90.0, max_value=90.0)
    lng = serializers.FloatField(min_value=-180.0, max_value=180.0)


class AnalyzeRouteRequestSerializer(serializers.Serializer):
    origin = LocationSerializer()
    destination = LocationSerializer()
    departure_time = serializers.CharField(required=False, allow_blank=True, default="")
    load_weight_lbs = serializers.FloatField(
        required=False, min_value=0.0, max_value=200000.0, default=35000.0
    )
    interval_miles = serializers.ChoiceField(
        choices=[10, 25, 50], required=False, default=25
    )
    use_demo_weather = serializers.BooleanField(required=False, default=False)

    def validate_departure_time(self, value: str) -> str:
        if not value:
            return ""
        try:
            parse_departure_time(value)
        except ValueError as exc:
            raise serializers.ValidationError(
                "departure_time must be a valid ISO-8601 timestamp."
            ) from exc
        return value


@api_view(["GET"])
def health_view(request):
    """Return service health status."""
    return Response({"status": "ok"}, status=status.HTTP_200_OK)


@api_view(["POST"])
def analyze_view(request):
    """Analyze 3 candidate truck routes with checkpoint weather risk and 0-48h heatmap."""
    serializer = AnalyzeRouteRequestSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(
            {"error": "Invalid request payload", "details": serializer.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    data = serializer.validated_data
    result = analyze_routes(
        origin=data["origin"],
        destination=data["destination"],
        departure_time_str=data.get("departure_time") or None,
        load_weight_lbs=float(data["load_weight_lbs"]),
        interval_miles=int(data["interval_miles"]),
        use_demo_weather=bool(data.get("use_demo_weather", False)),
    )
    return Response(result, status=status.HTTP_200_OK)

