from rest_framework import status
from rest_framework.authentication import TokenAuthentication
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .api_permissions import CanImportJobPostings
from .api_serializers import JobImportInputSerializer
from .importing import import_job


class JobImportAPIView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated, CanImportJobPostings]
    parser_classes = [JSONParser]

    def post(self, request):
        serializer = JobImportInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        company_data = serializer.validated_data["company"]
        job_data = serializer.validated_data["job"]

        result = import_job(
            company_name=company_data["name"],
            company_links=company_data["links"],
            title=job_data["title"],
            job_links=job_data["links"],
            notes=job_data["notes"],
        )

        if result.outcome == "deleted":
            return Response(
                {
                    "id": result.deleted_job_id,
                    "company": company_data["name"],
                    "title": job_data["title"],
                    "status": "deleted",
                    "created": False,
                },
                status=status.HTTP_200_OK,
            )
        return Response(
            self._job_response(result.job, created=result.created),
            status=status.HTTP_201_CREATED if result.created else status.HTTP_200_OK,
        )

    @staticmethod
    def _job_response(job, *, created):
        return {
            "id": job.pk,
            "company": job.company.name,
            "title": job.title,
            "status": job.status,
            "created": created,
        }
