FROM public.ecr.aws/amazonlinux/amazonlinux:2023-minimal
ARG TARGETARCH
RUN case "$TARGETARCH" in \
        arm64) arch=aarch64; digest=858dedb7b1d5dd0772a50145dd8379da5cff38f99a88a8b791814ce41b1b3fa7 ;; \
        amd64) arch=x86_64; digest=27b5021c673ecbd820d7bfaa333e69284f450483d51f1d3bafe6cc0a6999de44 ;; \
        *) exit 1 ;; esac \
    && curl -fsSL "https://downloads.aws.com/aws-emulator/packages/aws-emulator/LTS/aws-emulator-1.0.1246-1-$arch.rpm" -o /tmp/aws-emulator.rpm \
    && echo "$digest  /tmp/aws-emulator.rpm" | sha256sum -c - \
    && rpm -i /tmp/aws-emulator.rpm && mkdir -p /home/emulator && chown 1000 /home/emulator
USER 1000
ENV HOME=/home/emulator EMULATOR_BIND_ADDRESS=0.0.0.0
ENTRYPOINT ["aws-emulator"]
