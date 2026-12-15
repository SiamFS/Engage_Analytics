import { lazy, Suspense } from "react";
import { LoadingState } from "../components/Shared/VideoLoadingStates/VideoLoadingStates";

const lazyPage = (load) => {
  const Page = lazy(load);
  const LazyPage = (props) => (
    <Suspense fallback={<LoadingState message="Loading..." />}>
      <Page {...props} />
    </Suspense>
  );
  return LazyPage;
};

export default lazyPage;
