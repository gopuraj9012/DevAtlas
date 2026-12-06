using System.Web.Mvc;
using Shop.Core;
using Unity;
using Unity.Mvc5;

namespace Shop.Web
{
    public static class UnityConfig
    {
        public static void RegisterComponents()
        {
            var container = new UnityContainer();
            container.RegisterType<IOrderService, OrderService>();
            DependencyResolver.SetResolver(new UnityDependencyResolver(container));
        }
    }
}
